/*
 * Experimental in-process counter reader. Installed only as pinned source;
 * compiled for opt-in light telemetry or stopped tests. No direct raw sockets, kernel writes or privileged settings.
 * Build against the target FreeBSD headers. Fixed-width public ABI.
 */
#ifdef ASQM_COUNTER_FIXTURE
#include "native_counter_fixture.h"
#else
#include <sys/types.h>
#include <sys/socket.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <ifaddrs.h>
#include <netinet/in.h>
#endif
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* Scan at most one interface name, even for an unterminated input. */
static int
asqm_counter_name(const char *name)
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

EXPORT uint32_t
asqm_counter_abi(void)
{
    return 1;
}

static int
copy4(const struct sockaddr *sa, unsigned char *dst)
{
    if (!sa || sa->sa_family!=AF_INET ||
        sa->sa_len<offsetof(struct sockaddr_in,sin_addr)+4)
        return -1;
    memcpy(dst,(const unsigned char *)sa+offsetof(struct sockaddr_in,sin_addr),4);
    return 0;
}

static int
observe(const char *name, uint32_t *ifindex, uint64_t *rx, uint64_t *tx, unsigned char *local, int full)
{
    unsigned char ip[17] = {0};
    unsigned int addresses = 0;
    struct ifaddrs *head = NULL, *it;
    uint64_t in = 0, out = 0;
    unsigned int found = 0, index;
    if (name == NULL || ifindex == NULL || rx == NULL || tx == NULL ||
        !asqm_counter_name(name))
        return -1;
    index = if_nametoindex(name);
    if (index == 0 || getifaddrs(&head) != 0)
        return -1;
    for (it = head; it != NULL; it = it->ifa_next) {
        if (it->ifa_name == NULL || strcmp(it->ifa_name, name) != 0 ||
            it->ifa_addr == NULL)
            continue;
        if (local && it->ifa_addr->sa_family == AF_INET) {
            if (++addresses != 1 || copy4(it->ifa_addr,ip))
                goto invalid;
            if (full) {
                if (copy4(it->ifa_netmask,ip+4))
                    goto invalid;
                if (it->ifa_flags & IFF_POINTOPOINT) {
                    if ((it->ifa_flags & IFF_BROADCAST) || copy4(it->ifa_dstaddr,ip+8))
                        goto invalid;
                    ip[16]=1;
                } else if (it->ifa_flags & IFF_BROADCAST) {
                    if (copy4(it->ifa_broadaddr,ip+12))
                        goto invalid;
                    if (ip[12] || ip[13] || ip[14] || ip[15])
                        ip[16]=2;
                }
            }
        }
        if (it->ifa_addr->sa_family != AF_LINK)
            continue;
        if (it->ifa_data == NULL ||
            it->ifa_addr->sa_len < offsetof(struct sockaddr_dl, sdl_data)) {
            found = 0;
            break;
        }
        const struct sockaddr_dl *dl = (const void *)it->ifa_addr;
        const struct if_data *data = it->ifa_data;
        if (dl->sdl_index != index || data->ifi_datalen < sizeof(*data)) {
            found = 0;
            break;
        }
        if (++found != 1)
            break;
        in = data->ifi_ibytes;
        out = data->ifi_obytes;
    }
    freeifaddrs(head);
    if ((local && addresses != 1) || found != 1 || if_nametoindex(name) != index)
        return -1;
    /* Never publish partially verified data on failure. */
    *ifindex = index;
    if (local)
        memcpy(local, ip, full ? 17 : 4);
    *rx = in;
    *tx = out;
    return 0;
invalid:
    freeifaddrs(head);
    return -1;
}

EXPORT int
asqm_read_counters(const char *name, uint32_t *index, uint64_t *rx, uint64_t *tx)
{
    return observe(name, index, rx, tx, NULL, 0);
}

EXPORT int
asqm_read_wan(const char *name, uint32_t *index, uint64_t *rx, uint64_t *tx,
    unsigned char *local)
{
    return local ? observe(name, index, rx, tx, local, 0) : -1;
}

/* Same row layout as asqm_read_addresses, single IPv4 only. */
EXPORT int
asqm_read_link(const char *name, uint32_t *index, uint64_t *rx, uint64_t *tx,
    unsigned char *row)
{
    return row ? observe(name, index, rx, tx, row, 1) : -1;
}
