/*
 * Experimental read-only native measurement probe; NOT an installed helper.
 * Build against the target FreeBSD headers. No writes, packet transmission,
 * arbitrary sockopts, privilege changes, or user-supplied kernel buffers.
 */
#ifndef ASQM_DECODER_FIXTURE
#include <sys/param.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netinet/in.h>
#include <netinet/ip_fw.h>
#include <netinet/ip_dummynet.h>
#include <ifaddrs.h>
#endif
#include <inttypes.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifdef ASQM_DECODER_FIXTURE
/* Synthetic 32-bit bandwidth ABI, only for offline decoder testing.
 * Never use these declarations for a real kernel query. */
enum { DN_LINK=1, DN_FS=2, DN_SCH=3, DN_TEXT=9, DN_CMD_GET=0x82 };
struct dn_id {
    uint16_t len;
    uint8_t type, subtype;
    uint32_t id;
};
struct dn_link {
    struct dn_id oid;
    int32_t link_nr;
    uint32_t bandwidth;
    int delay;
    uint64_t burst;
};
#endif

#define BUFFER_LIMIT (1024u * 1024u)

#if !defined(ASQM_DECODER_FIXTURE) && !defined(ASQM_BANDWIDTH_LIBRARY)

static int
number(const char *s, uint32_t *out)
{
    uint32_t n = 0;
    if (*s == '\0' || strlen(s) > 5)
        return -1;
    for (; *s; ++s) {
        if (*s < '0' || *s > '9')
            return -1;
        n = n * 10 + (uint32_t)(*s - '0');
    }
    if (n == 0 || n >= DN_MAX_ID)
        return -1;
    *out = n;
    return 0;
}

static int
counters(const char *name)
{
    struct ifaddrs *head = NULL, *it;
    unsigned int index = if_nametoindex(name);
    uint64_t rx = 0, tx = 0;
    unsigned int found = 0;
    if (index == 0 || getifaddrs(&head) != 0)
        return -1;
    for (it = head; it != NULL; it = it->ifa_next) {
        if (it->ifa_name == NULL || strcmp(it->ifa_name, name) != 0 ||
            it->ifa_addr == NULL || it->ifa_addr->sa_family != AF_LINK)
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
        rx = data->ifi_ibytes;
        tx = data->ifi_obytes;
        ++found;
    }
    freeifaddrs(head);
    if (found != 1 || if_nametoindex(name) != index)
        return -1;
    printf("{\"schema\":1,\"ifindex\":%u,\"counters\":[%" PRIu64 ",%" PRIu64 "]}\n",
        index, rx, tx);
    return 0;
}

#endif

/* The kernel returns variable-length objects. memcpy avoids unaligned loads.
 * Never interpret a partial record or accept ambiguous selected link IDs.
 */
static int
links(const unsigned char *buf, size_t len, const uint32_t ids[2],
    uint64_t rates[2])
{
    size_t offset = 0;
    unsigned int seen[2] = {0, 0};
    uint64_t found[2] = {0, 0};
    if (buf == NULL || len > BUFFER_LIMIT || ids[0] == ids[1])
        return -1;
    while (offset < len) {
        struct dn_id oid;
        if (len - offset < sizeof(oid))
            return -1;
        memcpy(&oid, buf + offset, sizeof(oid));
        if (oid.len < sizeof(oid) || oid.len > len - offset)
            return -1;
        if (offset == 0) {
            if (oid.type != DN_CMD_GET || oid.subtype != DN_SCH ||
                oid.len != sizeof(oid) || oid.id <= sizeof(oid) || oid.id > BUFFER_LIMIT)
                return -1;
        } else if (oid.type == DN_LINK) {
            struct dn_link link;
            if (oid.len != sizeof(link))
                return -1;
            memcpy(&link, buf + offset, sizeof(link));
            for (size_t i = 0; i < 2; ++i) {
                if (link.link_nr > 0 && (uint32_t)link.link_nr == ids[i]) {
                    if (++seen[i] != 1 || link.bandwidth == 0 ||
                        link.delay != 0 || link.burst != 0)
                        return -1;
                    found[i] = link.bandwidth;
                }
            }
        } else if (oid.type < DN_FS || oid.type > DN_TEXT) {
            return -1;
        }
        offset += oid.len;
    }
    if (seen[0] != 1 || seen[1] != 1)
        return -1;
    rates[0] = found[0];
    rates[1] = found[1];
    return 0;
}

/* Exercise the actual target-header layout and decoder without any socket. */
#ifndef ASQM_BANDWIDTH_LIBRARY
static int
selftest(void)
{
    const uint32_t ids[2] = {10, 20};
    uint64_t rates[2] = {0, 0};
    struct dn_id header = {
        .len = sizeof(header), .type = DN_CMD_GET, .subtype = DN_SCH,
        .id = sizeof(header) + 2 * sizeof(struct dn_link)
    };
    struct dn_link first = {
        .oid = {.len = sizeof(first), .type = DN_LINK},
        .link_nr = 10, .bandwidth = 1500123456
    };
    struct dn_link second = {
        .oid = {.len = sizeof(second), .type = DN_LINK},
        .link_nr = 20, .bandwidth = 30000000
    };
    unsigned char buf[sizeof(header) + 2 * sizeof(first)];
    memcpy(buf, &header, sizeof(header));
    memcpy(buf + sizeof(header), &first, sizeof(first));
    memcpy(buf + sizeof(header) + sizeof(first), &second, sizeof(second));
    if (links(buf, sizeof(buf), ids, rates) != 0 ||
        rates[0] != 1500123456 || rates[1] != 30000000 ||
        links(buf, sizeof(buf) - 1, ids, rates) == 0)
        return -1;
    for (size_t size = 0; size < sizeof(buf); ++size) {
        rates[0] = 123;
        rates[1] = 456;
        if (links(buf, size, ids, rates) == 0 ||
            rates[0] != 123 || rates[1] != 456)
            return -1;
    }
    /* Try all single-byte substitutions. Any accepted result must have
     * two positive rates; failed parses must never publish partial output. */
    for (size_t i = 0; i < sizeof(buf); ++i) {
        unsigned char saved = buf[i];
        for (unsigned int value = 0; value <= 255; ++value) {
            buf[i] = (unsigned char)value;
            rates[0] = 123;
            rates[1] = 456;
            if (links(buf, sizeof(buf), ids, rates) == 0) {
                if (rates[0] == 0 || rates[1] == 0)
                    return -1;
            } else if (rates[0] != 123 || rates[1] != 456)
                return -1;
        }
        buf[i] = saved;
    }
    /* Deterministic multi-byte corruption and arbitrary length inputs.
     * This is a bounded regression corpus, not exhaustive fuzz coverage. */
    uint32_t seed = 0x61215u;
    for (unsigned int trial = 0; trial < 10000; ++trial) {
        unsigned char mutated[sizeof(buf)];
        memcpy(mutated, buf, sizeof(buf));
        for (unsigned int j = 0; j < 4; ++j) {
            seed = seed * 1664525u + 1013904223u;
            size_t pos = (size_t)(seed >> 8) % sizeof(mutated);
            mutated[pos] ^= (unsigned char)(seed >> 24);
        }
        seed = seed * 1664525u + 1013904223u;
        size_t size = trial % 2 == 0 ? sizeof(mutated) :
            (size_t)(seed >> 8) % (sizeof(mutated) + 1);
        rates[0] = 123;
        rates[1] = 456;
        if (links(mutated, size, ids, rates) == 0) {
            if (rates[0] == 0 || rates[1] == 0)
                return -1;
        } else if (rates[0] != 123 || rates[1] != 456)
            return -1;
    }
    memcpy(buf + sizeof(header) + sizeof(first), &first, sizeof(first));
    if (links(buf, sizeof(buf), ids, rates) == 0)
        return -1;
    first.oid.len = 0;
    memcpy(buf + sizeof(header), &first, sizeof(first));
    if (links(buf, sizeof(buf), ids, rates) == 0)
        return -1;
    puts("{\"schema\":1,\"ok\":true}");
    return 0;
}

#endif

#ifdef ASQM_DECODER_FIXTURE
/* This build has no socket, interface query or privileged operation. */
int
main(void)
{
    return selftest() == 0 ? 0 : 2;
}
#else
static int
read_bandwidth(const uint32_t ids[2], uint64_t out[2])
{
    if (!ids || !out || !ids[0] || !ids[1] || ids[0]>=DN_MAX_ID ||
        ids[1]>=DN_MAX_ID || ids[0]==ids[1])
        return -1;
    unsigned char *buf = calloc(1, BUFFER_LIMIT);
    if (buf == NULL)
        return -1;
    struct dn_id request = {
        .len = sizeof(request), .type = DN_CMD_GET,
        .subtype = DN_SCH, .id = DN_API_VERSION
    };
    memcpy(buf, &request, sizeof(request));
    socklen_t len = BUFFER_LIMIT;
    int fd = socket(AF_INET, SOCK_RAW | SOCK_CLOEXEC, IPPROTO_RAW);
    int result = -1;
    uint64_t rates[2] = {0, 0};
    if (fd >= 0) {
        /* Exactly one fixed, read-only operation, equivalent to sched show. */
        if (getsockopt(fd, IPPROTO_IP, IP_DUMMYNET3, buf, &len) == 0 &&
            len > sizeof(request) && len < BUFFER_LIMIT - 4096 &&
            links(buf, len, ids, rates) == 0) {
            out[0]=rates[0];
            out[1]=rates[1];
            result = 0;
        }
        close(fd);
    }
    free(buf);
    return result;
}

#ifdef ASQM_BANDWIDTH_LIBRARY
#define EXPORT __attribute__((visibility("default")))
EXPORT uint32_t
asqm_bandwidth_abi(void)
{
    return 1;
}

EXPORT uint32_t
asqm_bandwidth_bits(void)
{
    return 8 * sizeof(((struct dn_link *)0)->bandwidth);
}

EXPORT int
asqm_read_bandwidth(uint32_t first, uint32_t second, uint64_t rates[2])
{
    const uint32_t ids[2]={first,second};
    return read_bandwidth(ids,rates);
}
#else
static int
bandwidth(const uint32_t ids[2])
{
    uint64_t rates[2];
    if (read_bandwidth(ids,rates)!=0)
        return -1;
    printf("{\"schema\":1,\"ids\":[%" PRIu32 ",%" PRIu32
        "],\"bps\":[%" PRIu64 ",%" PRIu64 "],\"bandwidth_bits\":%zu}\n",
        ids[0],ids[1],rates[0],rates[1],
        8 * sizeof(((struct dn_link *)0)->bandwidth));
    return 0;
}

int
main(int argc, char **argv)
{
    uint32_t ids[2];
    if (argc == 2 && strcmp(argv[1], "selftest") == 0)
        return selftest() == 0 ? 0 : 2;
    if (argc == 3 && strcmp(argv[1], "counters") == 0 &&
        strlen(argv[2]) > 0 && strlen(argv[2]) < IFNAMSIZ &&
        strspn(argv[2], "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
            == strlen(argv[2]))
        return counters(argv[2]) == 0 ? 0 : 2;
    if (argc == 4 && strcmp(argv[1], "bandwidth") == 0 &&
        number(argv[2], &ids[0]) == 0 && number(argv[3], &ids[1]) == 0 &&
        ids[0] != ids[1])
        return bandwidth(ids) == 0 ? 0 : 2;
    return 2;
}

#endif
#endif
