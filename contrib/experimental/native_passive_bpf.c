/*
 * Lab-only native BPF descriptor and bounded record decoder.
 * No installation, service entry, packet injection or caller-supplied filter.
 * The fixture builds only the filter generator and decoder, not FreeBSD I/O.
 */
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#ifdef ASQM_BPF_FIXTURE
struct bpf_insn { uint16_t code; uint8_t jt,jf; uint32_t k; };
struct bpf_xhdr {
    struct { int64_t bt_sec; uint64_t bt_frac; } bh_tstamp;
    uint32_t bh_caplen,bh_datalen;
    uint16_t bh_hdrlen;
};
#define BPF_WORDALIGN(n) (((n)+sizeof(long)-1)&~(sizeof(long)-1))
#else
#include <sys/types.h>
#include <sys/capsicum.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <net/if.h>
#include <net/bpf.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#endif

#define EXPORT __attribute__((visibility("default")))
#define MAX_INSNS 64
#define MAX_HEADER 120
#define RAW_LAYOUT 0u
#define NULL_LAYOUT 4u
/* FreeBSD DLT_NULL: a native-endian 32-bit AF_INET prefix. */
#define INET_FAMILY 2u
#define MAX_RECORDS 128
#define MAX_BUFFER 16384
#define HEADER_MIN (offsetof(struct bpf_xhdr,bh_hdrlen)+sizeof(uint16_t))

struct asqm_record {
    uint64_t sec;
    uint32_t nsec,len;
    uint8_t data[MAX_HEADER];
};

EXPORT uint32_t asqm_bpf_abi(void) { return 2; }

static int
valid_scope(const uint8_t local[4], unsigned out)
{
    return local!=NULL && local[0]!=0 && local[0]!=127 && local[0]<224 && out<=1;
}

/* Exact instruction parity with passive_bpf_filter.py. No external bytecode. */
EXPORT int
asqm_bpf_filter(const uint8_t local[4], unsigned out, struct bpf_insn *result,
    size_t capacity)
{
    struct bpf_insn p[MAX_INSNS];
    size_t n=0;
    if (!valid_scope(local,out) || result==NULL || capacity<MAX_INSNS)
        return -1;
    uint32_t addr=((uint32_t)local[0]<<24)|((uint32_t)local[1]<<16)|
        ((uint32_t)local[2]<<8)|local[3];
    uint32_t lo=out?12:16, rem=out?16:12;
#define OP(c,k_) do { p[n++]=(struct bpf_insn){c,0,0,k_}; } while (0)
#define CHECK(c,k_) do { p[n++]=(struct bpf_insn){c,0,255,k_}; } while (0)
#define REJECT(c,k_) do { p[n++]=(struct bpf_insn){c,255,0,k_}; } while (0)
    OP(0x80,0); CHECK(0x35,40); REJECT(0x25,MAX_HEADER); OP(0x02,0);
    OP(0x30,0); OP(0x54,0xf0); CHECK(0x15,0x40);
    OP(0x30,0); OP(0x54,15); CHECK(0x35,5);
    OP(0x28,2); OP(0x61,0); CHECK(0x1d,0);
    OP(0x28,6); REJECT(0x45,0xbfff); OP(0x30,9); CHECK(0x15,6);
    OP(0x20,lo); CHECK(0x15,addr); OP(0x20,rem); REJECT(0x15,addr);
    OP(0x30,rem); REJECT(0x15,0); REJECT(0x15,127); REJECT(0x35,224);
    OP(0xb1,0); OP(0x48,0); REJECT(0x15,0); OP(0x48,2); REJECT(0x15,0);
    if (out) { OP(0x40,8); CHECK(0x15,0); }
    /* Exact plain or classic ECN setup flags; no other flag combinations. */
    OP(0x50,13); p[n++]=(struct bpf_insn){0x15,1,0,out?2:18};
    CHECK(0x15,out?194:82); OP(0x50,12); REJECT(0x45,15);
    OP(0x74,4); CHECK(0x35,5); OP(0x64,2); OP(0x0c,0);
    OP(0x61,0); CHECK(0x1d,0); OP(0x16,0);
    OP(0x06,0);
#undef OP
#undef CHECK
#undef REJECT
    for (size_t i=0;i<n;i++) {
        if (p[i].jt==255) p[i].jt=(uint8_t)(n-i-2);
        if (p[i].jf==255) p[i].jf=(uint8_t)(n-i-2);
    }
    memcpy(result,p,n*sizeof(*p));
    return (int)n;
}

/* Explicit DLT_NULL variant of the exact RAW filter. No caller bytecode.
 * A is the IP length after subtracting the proven four-byte prefix.
 * All packet accesses are shifted; RET A restores the frame length.
 * BPF word loads are network-order even when the prefix is host-order. */
EXPORT int
asqm_bpf_filter_layout(const uint8_t local[4], unsigned out,unsigned layout,
    struct bpf_insn *result,size_t capacity)
{
    if (layout==RAW_LAYOUT)
        return asqm_bpf_filter(local,out,result,capacity);
    if (layout!=NULL_LAYOUT || !result || capacity<MAX_INSNS)
        return -1;
    struct bpf_insn raw[MAX_INSNS],p[MAX_INSNS];
    int n=asqm_bpf_filter(local,out,raw,MAX_INSNS);
    if (n<1 || n+5>MAX_INSNS)
        return -1;
    uint32_t family=INET_FAMILY,word=0;
    const uint8_t *f=(const uint8_t *)&family;
    for (unsigned i=0;i<4;i++) word=(word<<8)|f[i];
    size_t k=0;
    p[k++]=(struct bpf_insn){0x20,0,0,0};
    p[k++]=(struct bpf_insn){0x15,0,255,word};
    /* Guard unsigned subtraction before adjusting packet length. */
    p[k++]=(struct bpf_insn){0x80,0,0,0};
    p[k++]=(struct bpf_insn){0x35,0,255,4};
    p[k++]=(struct bpf_insn){0x14,0,0,4};
    /* raw[0] is LD LEN, replaced above. The final RET A needs ADD K.
     * All conditional rejects in the raw program jump to its last row. */
    for (int i=1;i<n;i++) {
        struct bpf_insn v=raw[i];
        if (v.code==0x20 || v.code==0x28 || v.code==0x30 ||
            v.code==0x40 || v.code==0x48 || v.code==0x50 || v.code==0xb1)
            v.k+=4;
        /* Only branches to the final reject are relocated. The local
         * ECN accept branch skips one comparison, before RET expansion. */
        if (v.jt && i+1+v.jt==n-1) v.jt=255;
        if (v.jf && i+1+v.jf==n-1) v.jf=255;
        if (v.code==0x16) p[k++]=(struct bpf_insn){0x04,0,0,4};
        p[k++]=v;
    }
    for (size_t i=0;i<k;i++) {
        if (p[i].jt==255) p[i].jt=(uint8_t)(k-i-2);
        if (p[i].jf==255) p[i].jf=(uint8_t)(k-i-2);
    }
    memcpy(result,p,k*sizeof(*p));
    return (int)k;
}

/* Defense in depth: do not copy packet data if the header promise fails. */
static int
header_only(const uint8_t *p, size_t len, const uint8_t local[4], unsigned out)
{
    if (len<40 || len>MAX_HEADER || p[0]>>4!=4 || p[9]!=6 ||
        (((unsigned)p[2]<<8)|p[3])!=len ||
        ((((unsigned)p[6]<<8)|p[7])&0xbfff))
        return 0;
    size_t ip=(p[0]&15)*4u;
    if (ip<20 || ip+20>len)
        return 0;
    size_t tcp=(p[ip+12]>>4)*4u;
    const uint8_t *remote=p+(out?16:12);
    return tcp>=20 && ip+tcp==len && !(p[ip+12]&15) &&
        (p[ip+13]==(out?2:18) || p[ip+13]==(out?194:82)) && memcmp(p+(out?12:16),local,4)==0 &&
        memcmp(remote,local,4)!=0 && remote[0]!=0 && remote[0]!=127 &&
        remote[0]<224 && (p[ip]||p[ip+1]) && (p[ip+2]||p[ip+3]) &&
        (!out || !(p[ip+8]||p[ip+9]||p[ip+10]||p[ip+11]));
}

/* Atomic decoder: output unchanged on failure, including partial final record.
 * Timestamps are kernel monotonic nanoseconds, not wall clock or guessed ABI.
 */
EXPORT int
asqm_bpf_decode_layout(const uint8_t *buffer,size_t length,const uint8_t local[4],
    unsigned out,unsigned layout,struct asqm_record *records,size_t capacity)
{
    struct asqm_record rows[MAX_RECORDS];
    size_t pos=0,n=0;
    if (buffer==NULL || length>MAX_BUFFER || !valid_scope(local,out) ||
        (layout!=RAW_LAYOUT && layout!=NULL_LAYOUT) ||
        records==NULL || capacity>MAX_RECORDS || capacity==0)
        return -1;
    while (pos<length) {
        struct bpf_xhdr h;
        size_t remaining=length-pos;
        if (remaining<HEADER_MIN || n>=capacity)
            return -1;
        memset(&h,0,sizeof(h));
        memcpy(&h,buffer+pos,HEADER_MIN);
        if (h.bh_hdrlen<HEADER_MIN || h.bh_hdrlen>64 ||
            h.bh_hdrlen>remaining || h.bh_caplen!=h.bh_datalen ||
            h.bh_caplen>remaining-h.bh_hdrlen ||
            h.bh_tstamp.bt_sec<0 || h.bh_tstamp.bt_frac>=1000000000 ||
            h.bh_caplen<layout ||
            !header_only(buffer+pos+h.bh_hdrlen+layout,h.bh_caplen-layout,local,out))
            return -1;
        if (layout==NULL_LAYOUT) {
            uint32_t family;
            memcpy(&family,buffer+pos+h.bh_hdrlen,sizeof(family));
            if (family!=INET_FAMILY)
                return -1;
        }
        /* Initialize only records actually emitted; preserve zero padding. */
        memset(&rows[n],0,sizeof(rows[n]));
        rows[n].sec=(uint64_t)h.bh_tstamp.bt_sec;
        rows[n].nsec=(uint32_t)h.bh_tstamp.bt_frac;
        rows[n].len=h.bh_caplen-layout;
        if (n && (rows[n].sec<rows[n-1].sec ||
            (rows[n].sec==rows[n-1].sec && rows[n].nsec<rows[n-1].nsec)))
            return -1;
        memcpy(rows[n].data,buffer+pos+h.bh_hdrlen+layout,rows[n].len);
        n++;
        size_t used=(size_t)h.bh_hdrlen+h.bh_caplen;
        if (used==remaining) { pos=length; break; }
        size_t aligned=BPF_WORDALIGN(used);
        if (aligned>remaining)
            return -1;
        pos+=aligned;
    }
    memcpy(records,rows,n*sizeof(*rows));
    return (int)n;
}

EXPORT int
asqm_bpf_decode(const uint8_t *buffer,size_t length,const uint8_t local[4],
    unsigned out,struct asqm_record *records,size_t capacity)
{
    return asqm_bpf_decode_layout(buffer,length,local,out,RAW_LAYOUT,records,capacity);
}

#ifdef ASQM_BPF_FIXTURE
EXPORT size_t asqm_bpf_fixture_header(void) { return HEADER_MIN; }
EXPORT size_t asqm_bpf_fixture_align(size_t n) { return BPF_WORDALIGN(n); }
#else
/* Verify the exact capability mask and ioctl allowlist without attempting
 * to inject a packet or change an attached device. Also called by the
 * non-root child after entering capability mode. */
EXPORT int
asqm_bpf_verify(int fd)
{
    cap_rights_t actual,expected;
    unsigned long commands[2]={0,0};
    cap_rights_init(&expected,CAP_READ,CAP_EVENT,CAP_IOCTL);
    if (fd<0 || cap_rights_get(fd,&actual)!=0 ||
        !cap_rights_contains(&actual,&expected) ||
        !cap_rights_contains(&expected,&actual) ||
        cap_ioctls_get(fd,commands,2)!=1 || commands[0]!=BIOCGSTATS)
        return -1;
    return 0;
}

/* A separate privileged lab owner must verify source and route before/after
 * setup and each read. This function does not enter a process sandbox.
 * A read-only fd is returned with only READ/EVENT and one statistics ioctl.
 */
EXPORT int
asqm_bpf_open(const char *name,const uint8_t local[4],unsigned out,
    uint32_t *buffer_size,uint32_t *layout_out)
{
    struct bpf_insn insns[MAX_INSNS],deny={0x06,0,0,0};
    struct bpf_program reject={1,&deny},filter;
    struct bpf_version version;
    struct ifreq ifr;
    struct stat st;
    cap_rights_t rights;
    unsigned long allowed[]={BIOCGSTATS};
    unsigned int dlt=0, size=MAX_BUFFER,mode=0,one=1,
        direction=out?BPF_D_OUT:BPF_D_IN,stamp=BPF_T_NANOTIME_MONOTONIC,verify=0;
    unsigned int index;
    if (geteuid()!=0 || name==NULL || buffer_size==NULL || layout_out==NULL ||
        strnlen(name,IFNAMSIZ)==0 || strnlen(name,IFNAMSIZ)>=IFNAMSIZ ||
        strspn(name,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")!=strlen(name) ||
        !valid_scope(local,out) || (index=if_nametoindex(name))==0)
        return -1;
    int fd=open("/dev/bpf",O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
    if (fd<0)
        return -10;
    memset(&ifr,0,sizeof(ifr));
    memcpy(ifr.ifr_name,name,strlen(name)+1);
    /* Reject everything before attaching: no unfiltered capture window.
     * Never request promiscuous mode, injection, feedback or zero copy.
     */
    /* Fixed negative codes identify setup boundaries, never raw errno or
     * interface details. Every failure closes the descriptor. */
    int failure=-2;
    if (fstat(fd,&st)!=0 || !S_ISCHR(st.st_mode) ||
        ioctl(fd,BIOCVERSION,&version)!=0 || version.bv_major!=BPF_MAJOR_VERSION ||
        version.bv_minor<BPF_MINOR_VERSION)
        goto refused;
    failure=-13;
    if (ioctl(fd,BIOCSETF,&reject)!=0)
        goto refused;
    failure=-14;
    if (ioctl(fd,BIOCGETBUFMODE,&mode)!=0 || mode!=BPF_BUFMODE_BUFFER)
        goto refused;
    failure=-15;
    if (ioctl(fd,BIOCSBLEN,&size)!=0 || size==0 || size>MAX_BUFFER)
        goto refused;
    failure=-4;
    if (ioctl(fd,BIOCSETIF,&ifr)!=0)
        goto refused;
    failure=-5;
    if (ioctl(fd,BIOCGDLT,&dlt)!=0 || (dlt!=DLT_RAW && dlt!=DLT_NULL))
        goto refused;
    unsigned layout=dlt==DLT_NULL?NULL_LAYOUT:RAW_LAYOUT;
    int count=asqm_bpf_filter_layout(local,out,layout,insns,MAX_INSNS);
    if (count<1)
        goto refused;
    filter.bf_len=(unsigned int)count;
    filter.bf_insns=insns;
    failure=-6;
    if (ioctl(fd,BIOCSDIRECTION,&direction)!=0 ||
        ioctl(fd,BIOCGDIRECTION,&verify)!=0 || verify!=direction)
        goto refused;
    failure=-7;
    if (ioctl(fd,BIOCSTSTAMP,&stamp)!=0 ||
        ioctl(fd,BIOCGTSTAMP,&verify)!=0 || verify!=stamp)
        goto refused;
    failure=-16;
    if (ioctl(fd,BIOCIMMEDIATE,&one)!=0)
        goto refused;
    failure=-17;
    if (ioctl(fd,BIOCGBLEN,&size)!=0 || size==0 || size>MAX_BUFFER)
        goto refused;
    failure=-8;
    if (ioctl(fd,BIOCSETF,&filter)!=0)
        goto refused;
    failure=-18;
    if (if_nametoindex(name)!=index)
        goto refused;
    failure=-19;
    if (ioctl(fd,BIOCLOCK)!=0)
        goto refused;
    failure=-20;
    if (cap_ioctls_limit(fd,allowed,1)!=0)
        goto refused;
    failure=-21;
    if (cap_rights_limit(fd,cap_rights_init(&rights,CAP_READ,CAP_EVENT,CAP_IOCTL))!=0)
        goto refused;
    failure=-22;
    if (asqm_bpf_verify(fd)!=0)
        goto refused;
    *buffer_size=size;
    *layout_out=layout;
    return fd;
refused:
    close(fd);
    return failure;
}

/* One bounded, nonblocking read, with drop-counter bracket.
 * Return -1 on any uncertainty; caller discards the epoch and closes fd.
 * No partial result or packet dump on failure.
 */
EXPORT int
asqm_bpf_read(int fd,uint32_t buffer_size,const uint8_t local[4],unsigned out,unsigned layout,
    struct asqm_record *records,size_t capacity,uint32_t *drops)
{
    _Alignas(long) uint8_t buffer[MAX_BUFFER];
    struct bpf_stat first,last;
    struct asqm_record rows[MAX_RECORDS];
    if (fd<0 || buffer_size==0 || buffer_size>MAX_BUFFER ||
        !valid_scope(local,out) || records==NULL || capacity==0 ||
        capacity>MAX_RECORDS || drops==NULL)
        return -1;
    if (ioctl(fd,BIOCGSTATS,&first)!=0)
        return -2;
    ssize_t length=read(fd,buffer,buffer_size);
    if (length<0 && (errno==EAGAIN || errno==EWOULDBLOCK))
        length=0;
    else if (length<=0)
        return -3; /* EOF/detach is not a successful empty observation. */
    if (ioctl(fd,BIOCGSTATS,&last)!=0)
        return -4;
    if (first.bs_drop!=last.bs_drop || last.bs_drop!=0)
        return -5;
    /* Empty nonblocking read still passed both statistics checks. */
    if (length==0) {
        *drops=last.bs_drop;
        return 0;
    }
    int n=asqm_bpf_decode_layout(buffer,(size_t)length,local,out,layout,rows,capacity);
    if (n<0)
        return -6;
    memcpy(records,rows,(size_t)n*sizeof(*rows));
    *drops=last.bs_drop;
    return n;
}
#endif
