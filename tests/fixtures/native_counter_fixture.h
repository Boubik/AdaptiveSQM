/* Synthetic libc observations. Never compile this into a target library. */
#include <stdint.h>
#include <string.h>
#define IFNAMSIZ 16
#define AF_LINK 18
struct sockaddr {
    uint8_t sa_len, sa_family;
};
struct sockaddr_dl {
    uint8_t sdl_len, sdl_family;
    uint16_t sdl_index;
    char sdl_data[16];
};
struct if_data {
    uint16_t ifi_datalen;
    uint64_t ifi_ibytes, ifi_obytes;
};
struct ifaddrs {
    struct ifaddrs *ifa_next;
    char *ifa_name;
    struct sockaddr *ifa_addr;
    void *ifa_data;
    unsigned ifa_flags;
    struct sockaddr *ifa_netmask,*ifa_dstaddr,*ifa_broadaddr;
#define IFF_POINTOPOINT 16
#define IFF_BROADCAST 2
};
static unsigned mode, calls, frees;
static struct sockaddr_dl address;
static struct if_data data;
#define AF_INET 2
struct sockaddr_in { uint8_t len, family; uint16_t port; uint8_t sin_addr[4]; };
static struct sockaddr_in ip;
static struct ifaddrs rows[3];

__attribute__((visibility("default"))) void
fixture_mode(unsigned n)
{
    mode = n;
    calls = frees = 0;
}

__attribute__((visibility("default"))) unsigned
fixture_frees(void)
{
    return frees;
}

static unsigned
if_nametoindex(const char *name)
{
    ++calls;
    if (strcmp(name, "pppoe0") != 0 || mode == 1)
        return 0;
    return mode == 8 && calls > 1 ? 8 : 7;
}

static int
getifaddrs(struct ifaddrs **head)
{
    if (mode == 2)
        return -1;
    address = (struct sockaddr_dl){.sdl_len=sizeof(address),
        .sdl_family=AF_LINK, .sdl_index=mode==5 ? 8 : 7};
    if (mode==4)
        address.sdl_len=1;
    if (mode==9)
        address.sdl_family=2;
    data = (struct if_data){.ifi_datalen=mode==6 ? 1 : sizeof(data),
        .ifi_ibytes=UINT64_MAX, .ifi_obytes=UINT64_C(9223372036854775808)};
    rows[0]=(struct ifaddrs){.ifa_name="pppoe0",
        .ifa_addr=(struct sockaddr *)&address,.ifa_data=mode==3 ? 0 : &data,
        .ifa_next=mode==7 ? &rows[1] : 0};
    rows[1]=rows[0];
    rows[1].ifa_next=0;
    if (mode>=10) {
        if (mode==17) {
            static unsigned char unaligned[sizeof(data)+1];
            memcpy(unaligned+1,&data,sizeof(data));
            rows[0].ifa_data=unaligned+1;
        }
        ip=(struct sockaddr_in){mode==11 ? 2 : sizeof(ip),AF_INET,0,{192,0,2,1}};
        rows[0].ifa_next=&rows[1];
        rows[1].ifa_addr=(struct sockaddr *)&ip;
        static struct sockaddr_in mask={8,AF_INET,0,{255,255,255,255}};
        static struct sockaddr_in peer={8,AF_INET,0,{192,0,2,2}};
        rows[1].ifa_flags=mode==14 ? 18 : mode==15 ? 2 : 16;
        rows[1].ifa_netmask=mode==13 ? NULL : (struct sockaddr *)&mask;
        rows[1].ifa_dstaddr=mode==16 ? NULL : (struct sockaddr *)&peer;
        rows[1].ifa_broadaddr=(struct sockaddr *)&peer;
        rows[2]=rows[1];
        if (mode==12)
            rows[1].ifa_next=&rows[2];
    }
    *head=rows;
    return 0;
}

static void
freeifaddrs(struct ifaddrs *head)
{
    if (head==rows)
        ++frees;
}
