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
static void close_route(int fd) { if (fd == 42) ++closes; }
static int lookup_fd(int fd, const unsigned char *target, uint32_t *index,
    uint8_t *has, unsigned char *gw) {
    ++requests;
    if (fd != 42 || (failure == 2 && requests == 2))
        return -1;
    *index = failure == 3 && requests == 3 ? 9 : 7;
    *has = 1;
    for (unsigned j = 0; j < 4; ++j)
        gw[j] = target[j];
    return 0;
}
