/* Synthetic routing ABI for offline parser tests only. */
#include <stdint.h>
#define AF_INET 2
#define AF_LINK 18
#define IFNAMSIZ 16
#define RTM_VERSION 5
#define RTM_GET 4
#define RTF_UP 1
#define RTF_GATEWAY 2
#define RTF_REJECT 8
#define RTF_BLACKHOLE 4096
#define RTAX_DST 0
#define RTAX_GATEWAY 1
#define RTAX_IFP 4
#define RTAX_MAX 8
#define RTA_DST (1<<RTAX_DST)
#define RTA_GATEWAY (1<<RTAX_GATEWAY)
#define RTA_IFP (1<<RTAX_IFP)
struct rt_msghdr {
    uint16_t rtm_msglen;
    uint8_t rtm_version,rtm_type;
    uint16_t rtm_index,spare;
    int32_t rtm_flags,rtm_addrs,rtm_pid,rtm_seq,rtm_errno;
    uint32_t pad;
};
struct sockaddr_in {
    uint8_t sin_len,sin_family;
    uint16_t sin_port;
    uint8_t sin_addr[4],sin_zero[8];
};
struct sockaddr_dl {
    uint8_t sdl_len,sdl_family;
    uint16_t sdl_index;
    uint8_t sdl_type,sdl_nlen,sdl_alen,sdl_slen;
    char sdl_data[16];
};

/* Fixed simulated route requests for exercising the real batch loop. */
static unsigned opens, closes, requests, failure;
void fixture_batch(unsigned mode) {
    failure = mode;
    opens = closes = requests = 0;
}
unsigned fixture_counts(void) { return opens*100 + closes*10 + requests; }
static int open_route(void) { ++opens; return failure == 1 ? -1 : 42; }
static int close_route(int fd) {
    if (fd == 42) ++closes;
    return failure == 12 ? -1 : 0;
}
/* Intercept only the syscall boundary. Echo the requested address as
 * a synthetic gateway so callers can verify order and target replacement. */
#include <unistd.h>
#include <string.h>
static struct rt_msghdr sent;
static struct sockaddr_in dst;
static struct sockaddr_dl link_addr;
static ssize_t fixture_write(int fd, const void *buf, size_t n) {
    const unsigned char *p=buf;
    struct rt_msghdr h;
    ++requests;
    if(fd!=42 || n!=sizeof(h)+sizeof(dst)+sizeof(link_addr)) return -1;
    memcpy(&h,p,sizeof(h));
    memcpy(&dst,p+sizeof(h),sizeof(dst));
    memcpy(&link_addr,p+sizeof(h)+sizeof(dst),sizeof(link_addr));
    if(h.rtm_type!=RTM_GET || h.rtm_version!=RTM_VERSION ||
       h.rtm_pid!=getpid() || h.rtm_seq<=0 || h.rtm_seq==sent.rtm_seq ||
       h.rtm_addrs!=(RTA_DST|RTA_IFP) || h.rtm_msglen!=n ||
       dst.sin_family!=AF_INET || dst.sin_len!=sizeof(dst) || dst.sin_port ||
       link_addr.sdl_len!=sizeof(link_addr) || link_addr.sdl_family!=AF_LINK ||
       link_addr.sdl_index) return -1;
    if (requests>1 && h.rtm_seq-1!=sent.rtm_seq) return -1;
    sent=h;
    return failure==2 && requests==2 ? (ssize_t)n-1 : (ssize_t)n;
}
#define write fixture_write

/* Exercise the same deadline and nonblocking receive code as the live reader. */
#include <unistd.h>
#include <poll.h>
#include <errno.h>
static int rx_mode, rx_calls, rx_polls;
static int64_t millis(void) { return rx_mode==4 ? 9999 : 1; }
struct fixture_iovec { void *iov_base; size_t iov_len; };
struct fixture_msghdr { struct fixture_iovec *msg_iov; int msg_iovlen, msg_flags; };
static ssize_t fixture_recv(int fd, struct fixture_msghdr *msg, int flags) {
    ++rx_calls;
    if (fd!=42 || flags || msg->msg_iovlen!=1 || msg->msg_iov->iov_len!=8192)
        return 0;
    if (requests) {
        struct rt_msghdr h=sent;
        unsigned char *p=msg->msg_iov->iov_base;
        h.rtm_flags=RTF_UP|RTF_GATEWAY;
        h.rtm_addrs|=RTA_GATEWAY;
        h.rtm_msglen+=sizeof(dst);
        h.rtm_index=link_addr.sdl_index=(failure==3 && requests==3 ? 9 : 7);
        link_addr.sdl_nlen=1;
        link_addr.sdl_data[0]='p';
        if(failure==4) h.rtm_seq=0;
        if(failure==5) h.rtm_errno=1;
        if(failure==6 && requests==2) h.rtm_flags|=RTF_BLACKHOLE;
        if(failure==7 && requests==3) h.rtm_flags|=RTF_REJECT;
        if(failure==8 && requests==2) return 8193;
        if(failure==9 && requests==2) link_addr.sdl_data[0]='q';
        if(failure==10 && requests==3) link_addr.sdl_data[0]=0;
        if(failure==11 && requests==3) {
            link_addr.sdl_nlen=2;
            link_addr.sdl_data[1]='p';
        }
        memcpy(p,&h,sizeof(h));
        memcpy(p+sizeof(h),&dst,sizeof(dst));
        memcpy(p+sizeof(h)+sizeof(dst),&dst,sizeof(dst));
        memcpy(p+sizeof(h)+2*sizeof(dst),&link_addr,sizeof(link_addr));
        return h.rtm_msglen;
    }
    if (rx_mode==3) msg->msg_flags=8;
    if ((rx_mode==1 || rx_mode==2 || rx_mode==5) && rx_calls==1) {
        errno=EAGAIN;
        return -1;
    }
    return 32;
}
static int fixture_poll(struct pollfd *p, unsigned n, int timeout) {
    ++rx_polls;
    p->revents=POLLIN | (rx_mode==2 ? POLLERR : 0);
    return n==1 && timeout==749 && rx_mode!=5;
}
#define iovec fixture_iovec
#define msghdr fixture_msghdr
#define recvmsg fixture_recv
#define poll(p,n,t) fixture_poll(p,n,t)
#define MSG_TRUNC 8
