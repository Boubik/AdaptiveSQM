/* Synthetic getifaddrs layout, never used by target build. */
#include <stdint.h>
#include <string.h>
#define IFNAMSIZ 16
#define AF_INET 2
#define IFF_POINTOPOINT 16
#define IFF_BROADCAST 2
struct sockaddr { uint8_t sa_len,sa_family; };
struct sockaddr_in { uint8_t sin_len,sin_family; uint16_t sin_port; uint8_t sin_addr[4]; };
struct ifaddrs {
    struct ifaddrs *ifa_next;
    const char *ifa_name;
    unsigned ifa_flags;
    struct sockaddr *ifa_addr,*ifa_netmask,*ifa_dstaddr;
};
#define ifa_broadaddr ifa_dstaddr
static unsigned mode,calls,frees;
static struct sockaddr_in addr,mask,peer;
static struct ifaddrs rows[2];
__attribute__((visibility("default"))) void fixture_mode(unsigned n) { mode=n;calls=frees=0; }
__attribute__((visibility("default"))) unsigned fixture_frees(void) { return frees; }
static unsigned if_nametoindex(const char *name) {
    ++calls;
    if (mode==1 || strcmp(name,"pppoe0")!=0) return 0;
    return mode==9 && calls>1 ? 8 : 7;
}
static int getifaddrs(struct ifaddrs **head) {
    if (mode==2) return -1;
    addr=(struct sockaddr_in){.sin_len=sizeof(addr),.sin_family=AF_INET,.sin_addr={192,0,2,2}};
    mask=(struct sockaddr_in){.sin_len=sizeof(mask),.sin_family=AF_INET,.sin_addr={255,255,255,255}};
    peer=(struct sockaddr_in){.sin_len=sizeof(peer),.sin_family=AF_INET,.sin_addr={192,0,2,1}};
    if (mode==4) mask.sin_len=1;
    if (mode==5) peer.sin_family=18;
    if (mode==8) addr.sin_family=18;
    rows[0]=(struct ifaddrs){.ifa_name="pppoe0",.ifa_flags=mode==6?18:16,
        .ifa_addr=(struct sockaddr *)&addr,.ifa_netmask=mode==3?0:(struct sockaddr *)&mask,
        .ifa_dstaddr=(struct sockaddr *)&peer,.ifa_next=mode==7?&rows[1]:0};
    if (mode==10) rows[0].ifa_flags=IFF_BROADCAST;
    if (mode==11) rows[0].ifa_flags=0;
    rows[1]=rows[0]; rows[1].ifa_next=0; *head=rows; return 0;
}
static void freeifaddrs(struct ifaddrs *head) { if (head==rows) ++frees; }
