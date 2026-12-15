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
