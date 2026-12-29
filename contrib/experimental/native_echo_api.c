/* Broker-only ICMP. No socket creation, binding, target selection or writes
 * outside a single three-target echo round on borrowed connected sockets. */
#include <sys/types.h>
#include <sys/socket.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <time.h>
#include <poll.h>
#define EXPORT __attribute__((visibility("default")))

/* Pure ICMP codec in the pinned WAN library. No descriptor or receive
 * buffer crosses this ABI. Each 64-byte reply template contains the
 * entire expected ICMP message, including the independent challenge. */
static void
echo_sum(unsigned char *dst, uint32_t sum)
{
    /* Two folds suffice for every uint32_t, including carry from
     * the first addition. No data-dependent loop on random bytes. */
    sum = (sum & 65535u) + (sum >> 16);
    sum = (sum & 65535u) + (sum >> 16);
    dst[0] = (unsigned char)((~sum) >> 8);
    dst[1] = (unsigned char)~sum;
}

static void
echo_encode(const unsigned char *seed, uint16_t seq, unsigned char *out,
    unsigned char checks[6])
{
    const uint32_t base = ((uint32_t)seed[0] << 8) + seed[1] + seq;
    for (unsigned i = 0; i < 3; i++) {
        unsigned char *req = out + i * 64;
        req[0] = 8;
        req[1] = 0;
        req[4] = seed[0];
        req[5] = seed[1];
        req[6] = (unsigned char)(seq >> 8);
        req[7] = (unsigned char)seq;
        const unsigned char *payload = seed + 2 + i * 56;
        /* Seven unaligned loads. Sum alternating bytes in four lanes,
         * each bounded by 7*255. Reducing the lanes cannot exceed 7140.
         * Use the host order of the first byte to place the high sum. */
        const uint64_t mask = UINT64_C(0x00ff00ff00ff00ff);
        uint64_t even = 0, odd = 0;
        for (unsigned k = 8; k < 64; k += 8) {
            uint64_t word;
            memcpy(&word, payload+(k-8), sizeof(word));
            memcpy(req+k, &word, sizeof(word));
            even += word & mask;
            odd += (word >> 8) & mask;
        }
        const uint64_t lanes = UINT64_C(0x0001000100010001);
        uint32_t a = (uint32_t)((even * lanes) >> 48);
        uint32_t b = (uint32_t)((odd * lanes) >> 48);
        const uint16_t one = 1;
        uint32_t sum = base + (*(const unsigned char *)&one ?
            (a << 8) + b : (b << 8) + a);
        echo_sum(req + 2, sum + 0x0800u);
        echo_sum(checks + 2*i, sum);
    }
}

EXPORT int
asqm_echo_triplet_v1(const unsigned char *seed, size_t seed_len, uint16_t seq,
    unsigned char *out, size_t out_len)
{
    if (!seed || !out || seed_len != 170 || out_len != 384)
        return -1;
    unsigned char checks[6];
    echo_encode(seed, seq, out, checks);
    memcpy(out+192, out, 192);
    for (unsigned i = 0; i < 3; ++i) {
        unsigned char *reply = out+192+64*i;
        reply[0] = 0;
        memcpy(reply+2, checks+2*i, 2);
    }
    return 0;
}

#define ECHO_NS INT64_C(850000000)

static int64_t
echo_tick(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) || ts.tv_sec < 0 || ts.tv_nsec < 0 || ts.tv_nsec >= 1000000000L ||
        ts.tv_sec >= INT64_MAX / 1000000000)
        return -1;
    return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static int
echo_matches(const unsigned char *p, size_t n, const unsigned char *local,
    const unsigned char *peer, const unsigned char *expected)
{
    if (n < 84 || n > 124 || (p[0] >> 4) != 4 || p[9] != 1)
        return 0;
    size_t off = (p[0] & 15u) * 4;
    if (off < 20 || off + 64 != n || p[2] || p[3] != n ||
        (p[6] & 0xbf) || p[7] || memcmp(p+12,peer,4) || memcmp(p+16,local,4))
        return 0;
    p += off;
    /* Include every identity and payload byte. Allow the equivalent
     * negative zero checksum only when the expected checksum is zero. */
    unsigned diff = (p[0] ^ expected[0]) | (p[1] ^ expected[1]);
    /* Fixed work even on stale replies. IP options and the receive
     * buffer need not give the payload natural alignment. */
    uint32_t id, want;
    memcpy(&id, p+4, sizeof(id));
    memcpy(&want, expected+4, sizeof(want));
    uint64_t diff64 = (id ^ want) | diff;
    for (unsigned j = 8; j < 64; j += 8) {
        uint64_t got, ref;
        memcpy(&got, p+j, sizeof(got));
        memcpy(&ref, expected+j, sizeof(ref));
        diff64 |= got ^ ref;
    }
    return diff64 == 0 && ((p[2] == expected[2] && p[3] == expected[3]) ||
        (!expected[2] && !expected[3] && p[2] == 255 && p[3] == 255));
}

/* Result slots: sends, matches, next round-robin index, three RTTs in ns.
 * errno on transport failure. A failed or flooded round cannot supply RTTs. */
EXPORT int
asqm_echo_run_v1(const int fds[3], const unsigned char scope[16],
    const unsigned char seed[170], uint16_t seq, int64_t start, int64_t out[6])
{
    /* One byte beyond the maximum IPv4 header plus 64-byte message.
     * A truncated oversized datagram must still fail the length check. */
    unsigned char wire[192], checks[6], packet[125];
    struct pollfd slots[3];
    int64_t sent[3], last = start, rtt[3] = {-1,-1,-1};
    if (!fds || !scope || !seed || !out || start < 0 || out[2] < 0 || out[2] > 2)
        return EINVAL;
    unsigned cursor = (unsigned)out[2];
    out[0] = out[1] = 0;
    for (unsigned i = 0; i < 3; ++i) {
        out[i+3] = -1;
        if (fds[i] < 0 || fds[i] == fds[(i+1)%3] ||
            !memcmp(seed+2+i*56,seed+2+((i+1)%3)*56,56))
            return EINVAL;
        slots[i] = (struct pollfd){.fd=fds[i],.events=POLLIN};
    }
    echo_encode(seed, seq, wire, checks);
    /* Share a hard interruption budget across all descriptors and phases.
     * Retry only EINTR before transfer. Never replay a completed send. */
    unsigned interrupts = 0;
    for (unsigned i = 0; i < 3; ++i) {
        for (;;) {
            sent[i] = echo_tick();
            if (sent[i] < last || sent[i]-start >= ECHO_NS)
                return ETIMEDOUT;
            ssize_t n = send(fds[i],wire+i*64,64,MSG_DONTWAIT);
            if (n == 64)
                break;
            if (n >= 0)
                return EIO;
            if (errno != EINTR || ++interrupts > 3)
                return errno;
            last = sent[i];
        }
        /* Only after a complete send, reuse its slot as the expected
         * reply. Interrupted sends always retry the unmodified request. */
        wire[i*64] = 0;
        memcpy(wire+i*64+2, checks+2*i, 2);
        ++out[0];
        last = echo_tick();
        if (last < sent[i] || last-start >= ECHO_NS)
            return ETIMEDOUT;
    }
    unsigned reads = 0, empty = 0;
    while (reads < 96 && out[1] < 3 && empty < 4) {
        int64_t now = echo_tick();
        if (now < last)
            return EIO;
        if (now-start >= ECHO_NS)
            break;
        last = now;
        int ms = (int)((ECHO_NS-(now-start)+999999)/1000000);
        int ready = poll(slots,3,ms);
        if (ready < 0) {
            if (errno == EINTR && ++interrupts <= 3)
                continue; /* recalculate from the original deadline */
            return errno;
        }
        if (!ready)
            break;
        for (unsigned i = 0; i < 3; ++i) {
            if (slots[i].revents & POLLNVAL)
                return EBADF;
            if (slots[i].revents & POLLHUP)
                return ECONNRESET;
            if (slots[i].revents & POLLERR) {
                /* A pending socket error is consumed once. Always retire
                 * this round, including on an empty or malformed result.
                 * Only actual send/recv ENOBUFS may trigger buffer policy. */
                int error = 0;
                socklen_t len = sizeof(error);
                if (getsockopt(fds[i], SOL_SOCKET, SO_ERROR, &error, &len) == 0 &&
                    len == sizeof(error) && error > 0 && error != ENOBUFS)
                    return error;
                return EIO;
            }
        }
        /* Readiness is not a timestamp. A late wakeup must not
         * consume even one datagram after expiry. Socket faults above
         * retain priority, including on already matched descriptors. */
        now = echo_tick();
        if (now < last)
            return EIO;
        if (now-start >= ECHO_NS)
            break;
        last = now;
        unsigned base = cursor;
        ++empty;
        for (unsigned k = 0; k < 3 && reads < 96 && out[1] < 3; ++k) {
            unsigned i = (base+k)%3;
            if (rtt[i] >= 0 || !(slots[i].revents & POLLIN))
                continue;
            cursor = (i+1)%3;
            ssize_t n = recv(fds[i],packet,sizeof(packet),MSG_DONTWAIT);
            if (n < 0) {
                if (errno == EINTR && ++interrupts <= 3)
                    break; /* repoll, do not trust stale readiness */
                if (errno == EAGAIN || errno == EWOULDBLOCK)
                    continue;
                return errno;
            }
            now = echo_tick();
            if (now < last)
                return EIO;
            if (now-start >= ECHO_NS)
                goto done;
            last = now;
            ++reads;
            empty = 0;
            if (echo_matches(packet,(size_t)n,scope,scope+4+4*i,wire+64*i)) {
                /* A completed target cannot add quorum twice. Stop
                 * requesting data for it, but retain the fd for error
                 * reporting. The next round starts with a fresh challenge. */
                slots[i].events = 0;
                rtt[i] = now-sent[i];
                ++out[1];
            }
        }
    }
done:
    out[2] = cursor;
    if (reads < 96 || out[1] == 3)
        memcpy(out+3,rtt,sizeof(rtt));
    return 0;
}
