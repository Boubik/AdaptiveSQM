/*
 * Read-only route lookup for stopped trials and optional load observations.
 * Only fixed IPv4 RTM_GET requests. Never accepts arbitrary route messages
 * from the caller. Target headers define the ABI; synthetic fixtures do not.
 */
#ifdef ASQM_ROUTE_FIXTURE
#include "native_route_fixture.h"
#else
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <net/route.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#endif
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <poll.h>
#include <stdatomic.h>

#define EXPORT __attribute__((visibility("default")))
#define LIMIT 8192u
#ifndef ASQM_ROUTE_MS
#define ASQM_ROUTE_MS 750
#endif

static int64_t millis(void);

static ssize_t
receive_route(int fd, unsigned char response[LIMIT], int64_t start)
{
    int64_t now;
    struct iovec io = {.iov_base=response,.iov_len=LIMIT};
    struct msghdr msg = {.msg_iov=&io,.msg_iovlen=1};
    ssize_t n=recvmsg(fd,&msg,0);
    /* PF_ROUTE is nonblocking. Only wait if the reply isn't queued. */
    if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
        now=millis();
        if (now < start || now-start >= ASQM_ROUTE_MS)
            return -1;
        struct pollfd p = {.fd=fd,.events=POLLIN};
        if (poll(&p, 1, (int)(ASQM_ROUTE_MS-(now-start))) <= 0 ||
            !(p.revents & POLLIN) || (p.revents & (POLLERR|POLLHUP|POLLNVAL)))
            return -1;
        msg.msg_flags=0;
        io.iov_len=LIMIT;
        n=recvmsg(fd,&msg,0);
    }
    now=millis();
    if (now < start || now-start >= ASQM_ROUTE_MS)
        return -1;
    if (n <= 0 || (msg.msg_flags & MSG_TRUNC))
        return -1;
    return n;
}

#ifdef ASQM_ROUTE_FIXTURE
EXPORT int
fixture_receive(int mode)
{
    unsigned char response[LIMIT];
    rx_mode=mode;
    rx_calls=rx_polls=0;
    int success=receive_route(42,response,0)>0;
    return success*100+10*rx_polls+rx_calls;
}
#endif

/* Return 1 for an unrelated notification, -1 for invalid/unsupported
 * matching reply, 0 for validated output. No partial output on failure. */
static int
decode(const unsigned char *buf, size_t len, int32_t pid, int32_t seq,
    uint32_t *index, uint8_t *has_gateway, unsigned char gateway[4])
{
    struct rt_msghdr h;
    uint32_t ifindex = 0;
    unsigned char gw[4] = {0};
    uint8_t has = 0;
    if (len < 4 || len > LIMIT)
        return -1;
    /* Non-GET notifications may have shorter, different headers. */
    if (buf[2] != RTM_VERSION)
        return -1;
    if (buf[3] != RTM_GET)
        return 1;
    if (len < sizeof(h))
        return -1;
    memcpy(&h, buf, sizeof(h));
    if (h.rtm_msglen != len)
        return -1;
    if (h.rtm_pid != pid || h.rtm_seq != seq)
        return 1;
    if (h.rtm_errno || h.rtm_index == 0 ||
        !(h.rtm_flags & RTF_UP) ||
        (h.rtm_flags & (RTF_REJECT | RTF_BLACKHOLE)) ||
        (h.rtm_addrs & ~((1u << RTAX_MAX)-1u)) ||
        !(h.rtm_addrs & RTA_DST) || !(h.rtm_addrs & RTA_IFP))
        return -1;
    size_t off = sizeof(h);
    for (unsigned i = 0; i < RTAX_MAX; ++i) {
        if (!(h.rtm_addrs & (1u << i)))
            continue;
        if (len - off < 2)
            return -1;
        size_t n = buf[off];
        unsigned family = buf[off+1];
        size_t aligned = n ? (n + sizeof(long)-1) & ~(sizeof(long)-1) : sizeof(long);
        if (aligned > len-off || (n && n < 2))
            return -1;
        if (i == RTAX_DST) {
            if (family != AF_INET || n < offsetof(struct sockaddr_in, sin_addr)+4)
                return -1;
        } else if (i == RTAX_IFP) {
            struct sockaddr_dl dl = {0};
            size_t base = offsetof(struct sockaddr_dl, sdl_data);
            if (family != AF_LINK || n < base)
                return -1;
            memcpy(&dl, buf+off, base);
            if (!dl.sdl_index || dl.sdl_index != h.rtm_index ||
                !dl.sdl_nlen || dl.sdl_nlen >= IFNAMSIZ ||
                base + dl.sdl_nlen + dl.sdl_alen + dl.sdl_slen > n)
                return -1;
            ifindex = dl.sdl_index;
        } else if (i == RTAX_GATEWAY && (h.rtm_flags & RTF_GATEWAY)) {
            if (family != AF_INET || n < offsetof(struct sockaddr_in, sin_addr)+4)
                return -1; /* IPv6 and link-layer gateways not yet supported */
            memcpy(gw, buf+off+offsetof(struct sockaddr_in, sin_addr), 4);
            has = 1;
        }
        off += aligned;
    }
    if (off != len || !ifindex || (!!(h.rtm_flags & RTF_GATEWAY) != has))
        return -1;
    *index = ifindex;
    *has_gateway = has;
    memcpy(gateway, gw, 4);
    return 0;
}

EXPORT uint32_t
asqm_route_abi(void)
{
    return 1;
}

#ifdef ASQM_ROUTE_FIXTURE
EXPORT int
fixture_decode(const unsigned char *buf, size_t len, int32_t pid, int32_t seq,
    uint32_t *index, uint8_t *has_gateway, unsigned char gateway[4])
{
    return decode(buf, len, pid, seq, index, has_gateway, gateway);
}
#else
static _Atomic uint32_t sequence = 0;

static int64_t
millis(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0)
        return -1;
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* Fixed single-host lookup, in the calling process's FIB. No caching.
 * AF_ROUTE write is a GET request, not a routing-table mutation. */
static int
lookup_fd(int fd, const unsigned char target[4], uint32_t *index,
    uint8_t *has_gateway, unsigned char gateway[4])
{
    if (!target || !index || !has_gateway || !gateway)
        return -1;
    struct {
        struct rt_msghdr h;
        struct sockaddr_in dst;
        struct sockaddr_dl ifp;
    } request;
    memset(&request, 0, sizeof(request));
    size_t dstlen = (sizeof(request.dst)+sizeof(long)-1) & ~(sizeof(long)-1);
    size_t ifplen = (sizeof(request.ifp)+sizeof(long)-1) & ~(sizeof(long)-1);
    unsigned char message[sizeof(struct rt_msghdr)+128] = {0};
    size_t length = sizeof(request.h)+dstlen+ifplen;
    if (length > sizeof(message))
        return -1;
    request.h.rtm_msglen = (unsigned short)length;
    request.h.rtm_version = RTM_VERSION;
    request.h.rtm_type = RTM_GET;
    request.h.rtm_addrs = RTA_DST | RTA_IFP;
    request.h.rtm_pid = getpid();
    request.h.rtm_seq = (int32_t)(atomic_fetch_add(&sequence, 1) % INT32_MAX + 1);
    request.dst.sin_len = sizeof(request.dst);
    request.dst.sin_family = AF_INET;
    memcpy(&request.dst.sin_addr, target, 4);
    request.ifp.sdl_len = sizeof(request.ifp);
    request.ifp.sdl_family = AF_LINK;
    memcpy(message, &request.h, sizeof(request.h));
    memcpy(message+sizeof(request.h), &request.dst, sizeof(request.dst));
    memcpy(message+sizeof(request.h)+dstlen, &request.ifp, sizeof(request.ifp));
    int result = -1;
    int64_t start = millis();
    if (start < 0 || write(fd, message, length) != (ssize_t)length)
        goto done;
    for (unsigned attempt=0; attempt<64; ++attempt) {
        int64_t now=millis();
        if (now < start || now-start >= ASQM_ROUTE_MS)
            break;
        unsigned char response[LIMIT];
        ssize_t n=receive_route(fd,response,start);
        if (n <= 0)
            break;
        int parsed=decode(response,(size_t)n,request.h.rtm_pid,request.h.rtm_seq,index,has_gateway,gateway);
        if (parsed==0) {
            result=0;
            break;
        }
        if (parsed<0)
            break;
    }
done:
    return result;
}

static int
open_route(void)
{
    return socket(PF_ROUTE, SOCK_RAW | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
}

static void
close_route(int fd)
{
    close(fd);
}

EXPORT int
asqm_route_lookup(const unsigned char target[4], uint32_t *index,
    uint8_t *has_gateway, unsigned char gateway[4])
{
    int fd = open_route();
    if (fd < 0)
        return -1;
    int result = lookup_fd(fd, target, index, has_gateway, gateway);
    close_route(fd);
    return result;
}
#endif

/* One short-lived socket per observation boundary, never across samples.
 * Each GET retains its own sequence, deadline and unrelated-message budget. */
EXPORT int
asqm_route_batch(const unsigned char targets[12], uint32_t *index,
    uint8_t has[3], unsigned char gateways[12])
{
    uint32_t selected = 0;
    uint8_t flags[3];
    unsigned char addresses[12];
    if (!targets || !index || !has || !gateways)
        return -1;
    int fd = open_route();
    if (fd < 0)
        return -1;
    for (unsigned i = 0; i < 3; ++i) {
        uint32_t current = 0;
        if (lookup_fd(fd, targets+4*i, &current, &flags[i], addresses+4*i) ||
            !current || (i && current != selected)) {
            close_route(fd);
            return -1;
        }
        selected = current;
    }
    close_route(fd);
    *index = selected;
    memcpy(has, flags, sizeof(flags));
    memcpy(gateways, addresses, sizeof(addresses));
    return 0;
}
