/* Experimental IPv4 address observation. Not a full route identity.
 * Output rows: address, netmask, peer, broadcast (network byte order),
 * followed by a bitmask indicating peer (1) and broadcast (2).
 * No mutation, no socket requests authored by this library.
 */
#ifdef ASQM_ADDRESS_FIXTURE
#include "native_address_fixture.h"
#else
#include <sys/types.h>
#include <sys/socket.h>
#include <net/if.h>
#include <netinet/in.h>
#include <ifaddrs.h>
#endif
#include <stddef.h>
#include <stdint.h>
#include <string.h>
/* Scan at most one interface name, even for an unterminated input. */
static int
asqm_address_name(const char *name)
{
    for (unsigned i=0;i<IFNAMSIZ;++i) {
        unsigned char c=(unsigned char)name[i];
        if (!c)
            return i!=0;
        if (!(c>='a' && c<='z') && !(c>='A' && c<='Z') &&
            !(c>='0' && c<='9') && c!='_')
            return 0;
    }
    return 0;
}

#define EXPORT __attribute__((visibility("default")))
#define ROWS 64u
#define WIDTH 17u

EXPORT uint32_t
asqm_address_abi(void)
{
    return 1;
}

static int
ipv4(const struct sockaddr *sa, unsigned char *out)
{
    if (!sa || sa->sa_family!=AF_INET ||
        sa->sa_len < offsetof(struct sockaddr_in,sin_addr)+4)
        return -1;
    memcpy(out,(const unsigned char *)sa+offsetof(struct sockaddr_in,sin_addr),4);
    return 0;
}

EXPORT int
asqm_read_addresses(const char *name, uint32_t *index,
    uint32_t *count, unsigned char *out, uint32_t capacity)
{
    if (!name || !index || !count || !out || capacity==0 || capacity>ROWS ||
        !asqm_address_name(name))
        return -1;
    unsigned int idx=if_nametoindex(name);
    struct ifaddrs *head=NULL;
    if (!idx || getifaddrs(&head)!=0)
        return -1;
    unsigned char rows[ROWS][WIDTH];
    uint32_t used=0;
    int ok=1;
    for (struct ifaddrs *it=head;it;it=it->ifa_next) {
        if (!it->ifa_addr || it->ifa_addr->sa_family!=AF_INET ||
            !it->ifa_name || it->ifa_name[0]!=name[0] || strcmp(it->ifa_name,name)!=0)
            continue;
        if (used>=capacity) {
            ok=0;
            break;
        }
        /* Only the selected row can escape. Initialize all optional bytes. */
        memset(rows[used]+8,0,WIDTH-8);
        if (ipv4(it->ifa_addr,rows[used])!=0 ||
            ipv4(it->ifa_netmask,rows[used]+4)!=0) {
            ok=0;
            break;
        }
        if (it->ifa_flags & IFF_POINTOPOINT) {
            if ((it->ifa_flags & IFF_BROADCAST) ||
                ipv4(it->ifa_dstaddr,rows[used]+8)!=0) {
                ok=0;
                break;
            }
            rows[used][16]=1;
        } else if (it->ifa_flags & IFF_BROADCAST) {
            if (ipv4(it->ifa_broadaddr,rows[used]+12)!=0) {
                ok=0;
                break;
            }
            /* ifconfig omits zero broadcast. */
            if (rows[used][12] || rows[used][13] || rows[used][14] || rows[used][15])
                rows[used][16]=2;
        }
        for (uint32_t j=0;j<used;++j) {
            if (memcmp(rows[j],rows[used],WIDTH)==0)
                ok=0;
        }
        if (!ok)
            break;
        ++used;
    }
    freeifaddrs(head);
    if (!ok || !used || if_nametoindex(name)!=idx)
        return -1;
    memcpy(out,rows,used*WIDTH);
    *index=idx;
    *count=used;
    return 0;
}
