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
    if (n <= 0 || n > (ssize_t)LIMIT || (msg.msg_flags & MSG_TRUNC))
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

/* Index reuse or a rename during the three GETs must invalidate the
 * entire boundary. Keep this identity local to the current socket. */
struct route_name {
    unsigned char bytes[IFNAMSIZ];
    size_t length;
};
_Static_assert(RTAX_MAX>0 && RTAX_MAX<32, "unsupported address bitmap");

/* Return 1 for an unrelated notification, -1 for invalid/unsupported
 * matching reply, 0 for validated output. No partial output on failure. */
static int
decode(const unsigned char *buf, size_t len, int32_t pid, int32_t seq,
    uint32_t *index, uint8_t *has_gateway, unsigned char gateway[4],
    struct route_name *name)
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
    /* Skip the trailing metrics block. Only the routing header through
     * rtm_errno is used below on the supported ABI. */
    _Static_assert(offsetof(struct rt_msghdr,rtm_errno)>offsetof(struct rt_msghdr,rtm_seq) &&
                   offsetof(struct rt_msghdr,rtm_errno)>offsetof(struct rt_msghdr,rtm_index) &&
                   offsetof(struct rt_msghdr,rtm_errno)>offsetof(struct rt_msghdr,rtm_flags) &&
                   offsetof(struct rt_msghdr,rtm_errno)>offsetof(struct rt_msghdr,rtm_addrs) &&
                   offsetof(struct rt_msghdr,rtm_errno)>offsetof(struct rt_msghdr,rtm_pid),
                   "unsupported routing header layout");
    memcpy(&h,buf,offsetof(struct rt_msghdr,rtm_errno)+sizeof(h.rtm_errno));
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
    /* Sockaddrs are packed in ascending slot order, with absent slots omitted. */
    for (unsigned bits=(unsigned)h.rtm_addrs; bits; bits &= bits-1u) {
        const unsigned slot = bits & (0u-bits);
        if (len - off < 2)
            return -1;
        size_t n = buf[off];
        unsigned family = buf[off+1];
        size_t aligned = n ? (n + sizeof(long)-1) & ~(sizeof(long)-1) : sizeof(long);
        if (aligned > len-off || (n && n < 2))
            return -1;
        if (slot == RTA_DST) {
            if (family != AF_INET || n < offsetof(struct sockaddr_in, sin_addr)+4)
                return -1;
        } else if (slot == RTA_IFP) {
            struct sockaddr_dl dl = {0};
            size_t base = offsetof(struct sockaddr_dl, sdl_data);
            if (family != AF_LINK || n < base)
                return -1;
            memcpy(&dl, buf+off, base);
            if (!dl.sdl_index || dl.sdl_index != h.rtm_index ||
                !dl.sdl_nlen || dl.sdl_nlen >= IFNAMSIZ ||
                base + dl.sdl_nlen + dl.sdl_alen + dl.sdl_slen > n)
                return -1;
            const unsigned char *label=buf+off+base;
            if ((!name || !name->length) && memchr(label,0,dl.sdl_nlen))
                return -1;
            if (name) {
                if (!name->length) {
                    memcpy(name->bytes,label,dl.sdl_nlen);
                    name->length=dl.sdl_nlen;
                } else if (name->length!=dl.sdl_nlen ||
                           memcmp(name->bytes,label,name->length)!=0)
                    return -1;
            }
            ifindex = dl.sdl_index;
        } else if (slot == RTA_GATEWAY && (h.rtm_flags & RTF_GATEWAY)) {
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
    return decode(buf, len, pid, seq, index, has_gateway, gateway,NULL);
}
#else

static int64_t
millis(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0)
        return -1;
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

#endif

static _Atomic uint32_t sequence = 0;

/* Reserve three positive sequence numbers per socket in one atomic
 * operation. Skip the short tail instead of wrapping inside a batch. */
static int32_t
first_sequence(void)
{
    uint32_t old=atomic_load_explicit(&sequence,memory_order_relaxed);
    for (;;) {
        uint32_t base=old>INT32_MAX-3u ? 0u : old;
        if (atomic_compare_exchange_weak_explicit(&sequence,&old,base+3u,
                memory_order_relaxed,memory_order_relaxed))
            return (int32_t)(base+1u);
    }
}
#ifdef ASQM_ROUTE_FIXTURE
EXPORT void fixture_wrap(void) { atomic_store(&sequence,INT32_MAX-2u); }
#endif

/* One stack-local wire template per socket. Use explicit aligned slots
 * rather than relying on padding between sockaddr fields in a C struct. */
#define ASQM_SLOT(t) ((sizeof(t)+sizeof(long)-1) & ~(sizeof(long)-1))
struct route_query {
    struct rt_msghdr header;
    unsigned char dst[ASQM_SLOT(struct sockaddr_in)];
    unsigned char ifp[ASQM_SLOT(struct sockaddr_dl)];
};
#define ASQM_WIRE_SIZE (offsetof(struct route_query, ifp)+sizeof(((struct route_query *)0)->ifp))
_Static_assert(offsetof(struct route_query,dst)==sizeof(struct rt_msghdr), "route layout");
_Static_assert(ASQM_WIRE_SIZE<=sizeof(struct rt_msghdr)+128, "route request too large");

static void
prepare_query(struct route_query *q)
{
    memset(q,0,sizeof(*q));
    q->header.rtm_msglen=ASQM_WIRE_SIZE;
    q->header.rtm_type=RTM_GET;
    q->header.rtm_version=RTM_VERSION;
    q->header.rtm_addrs=RTA_DST | RTA_IFP;
    q->header.rtm_pid=getpid();
    q->dst[offsetof(struct sockaddr_in,sin_len)]=sizeof(struct sockaddr_in);
    q->dst[offsetof(struct sockaddr_in,sin_family)]=AF_INET;
    q->ifp[offsetof(struct sockaddr_dl,sdl_len)]=sizeof(struct sockaddr_dl);
    q->ifp[offsetof(struct sockaddr_dl,sdl_family)]=AF_LINK;
    q->header.rtm_seq=first_sequence();
}

static int
lookup_fd(int fd, struct route_query *q, const unsigned char target[4],
    uint32_t *index, uint8_t *has_gateway, unsigned char gateway[4],
    struct route_name *name)
{
    if (!target || !index || !has_gateway || !gateway)
        return -1;
    memcpy(q->dst+offsetof(struct sockaddr_in,sin_addr),target,4);
    int result = -1;
    int64_t start = millis();
    if (start < 0 || write(fd, q, ASQM_WIRE_SIZE) != (ssize_t)ASQM_WIRE_SIZE)
        goto done;
    /* Nonblocking receive checks elapsed time after every read and
     * before any wait. Check the original deadline again on retries. */
    for (unsigned attempt=0; attempt<64; ++attempt) {
        if (attempt) {
            int64_t now=millis();
            if (now < start || now-start >= ASQM_ROUTE_MS)
                break;
        }
        unsigned char response[LIMIT];
        ssize_t n=receive_route(fd,response,start);
        if (n <= 0)
            break;
        int parsed=decode(response,(size_t)n,q->header.rtm_pid,q->header.rtm_seq,index,has_gateway,gateway,name);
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

#ifndef ASQM_ROUTE_FIXTURE
static int
open_route(void)
{
    return socket(PF_ROUTE, SOCK_RAW | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
}

static int
close_route(int fd)
{
    return close(fd);
}
#endif

EXPORT int
asqm_route_lookup(const unsigned char target[4], uint32_t *index,
    uint8_t *has_gateway, unsigned char gateway[4])
{
    if (!target || !index || !has_gateway || !gateway)
        return -1;
    struct route_query query;
    prepare_query(&query);
    int fd = open_route();
    if (fd < 0)
        return -1;
    uint32_t selected;
    uint8_t flag;
    unsigned char address[4];
    int result = lookup_fd(fd, &query, target, &selected, &flag, address, NULL);
    if (close_route(fd) != 0 || result != 0)
        return -1;
    *index = selected;
    *has_gateway = flag;
    memcpy(gateway, address, sizeof(address));
    return 0;
}

/* One short-lived socket per observation boundary, never across samples.
 * Each GET retains its own sequence, deadline and unrelated-message budget. */
EXPORT int
asqm_route_batch(const unsigned char targets[12], uint32_t *index,
    uint8_t has[3], unsigned char gateways[12])
{
    struct route_name name={0};
    uint32_t selected = 0;
    uint8_t flags[3];
    unsigned char addresses[12];
    /* Mirror the three-distinct-target contract at the native boundary,
     * before opening a socket or changing any output slot. */
    if (!targets || !index || !has || !gateways ||
        !memcmp(targets,targets+4,4) || !memcmp(targets,targets+8,4) ||
        !memcmp(targets+4,targets+8,4))
        return -1;
    struct route_query query;
    prepare_query(&query);
    int fd = open_route();
    if (fd < 0)
        return -1;
    for (unsigned i = 0; i < 3; ++i) {
        if (i)
            ++query.header.rtm_seq;
        uint32_t current = 0;
        if (lookup_fd(fd, &query, targets+4*i, &current, &flags[i], addresses+4*i,&name) ||
            !current || (i && current != selected)) {
            close_route(fd);
            return -1;
        }
        selected = current;
    }
    if (close_route(fd) != 0)
        return -1;
    *index = selected;
    memcpy(has, flags, sizeof(flags));
    memcpy(gateways, addresses, sizeof(addresses));
    return 0;
}
