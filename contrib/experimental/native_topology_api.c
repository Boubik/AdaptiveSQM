/*
 * Experimental Dummynet topology observation, measurement only.
 * Validate the selected link/scheduler/child relationships using two fixed
 * read-only dumps. Rule ownership and FQ-CoDel extra parameters still require
 * independent checks. Synthetic fixture declarations are not a kernel ABI.
 */
#ifdef ASQM_TOPOLOGY_FIXTURE
#include "native_topology_fixture.h"
#else
#include <sys/param.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <net/if.h> /* ip_fw.h requires IFNAMSIZ / IF_NAMESIZE */
#include <netinet/in.h>
#include <netinet/ip_fw.h>
#include <netinet/ip_dummynet.h>
#endif
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define EXPORT __attribute__((visibility("default")))
#define LIMIT (1024u*1024u)

static int
selected(uint32_t value,const uint32_t ids[2])
{
    return value==ids[0]?0:value==ids[1]?1:-1;
}

static int
valid_ids(const uint32_t ids[2])
{
    return ids && ids[0] && ids[1] && ids[0]<DN_MAX_ID &&
        ids[1]<DN_MAX_ID && ids[0]!=ids[1];
}

static int
header(const unsigned char *buf,size_t len,uint8_t subtype)
{
    struct dn_id h;
    if (!buf || len<sizeof(h) || len>LIMIT)
        return -1;
    memcpy(&h,buf,sizeof(h));
    return h.len==sizeof(h) && h.type==DN_CMD_GET && h.subtype==subtype &&
        h.id>=len && h.id<=LIMIT ? 0:-1;
}

static int
next(const unsigned char *buf,size_t len,size_t off,struct dn_id *h)
{
    if (off>len || len-off<sizeof(*h))
        return -1;
    memcpy(h,buf+off,sizeof(*h));
    return h->len>=sizeof(*h) && h->len<=len-off ? 0:-1;
}

/* Only called after a validated child list or flowset. The kernel may
 * append many fixed-size accounting rows. Check every header, including
 * short tails, without re-entering the topology parser for each flow.
 * Leave the first non-flow record to the normal bounded decoder. */
_Static_assert(sizeof(struct dn_flow)<=UINT16_MAX,"flow too large for dn_id");
_Static_assert(sizeof(struct dn_flow)>=sizeof(struct dn_id),"short flow header");
/* Call only on complete strides. Use memcpy for unaligned headers
 * and keep the mask outside the reduction for all group sizes. */
static inline uint32_t
flow_diff4(const unsigned char *p,uint32_t expected)
{
    const size_t stride=sizeof(struct dn_flow);
    uint32_t a,b,c,d;
    memcpy(&a,p,sizeof(a));
    memcpy(&b,p+stride,sizeof(b));
    memcpy(&c,p+2*stride,sizeof(c));
    memcpy(&d,p+3*stride,sizeof(d));
    return (a^expected)|(b^expected)|(c^expected)|(d^expected);
}

static inline uint32_t
flow_diff8(const unsigned char *p,uint32_t expected)
{
    return flow_diff4(p,expected)|flow_diff4(p+4*sizeof(struct dn_flow),expected);
}

static int
flow_run(const unsigned char *buf,size_t len,size_t *offset)
{
    size_t off=*offset;
    /* Empty runs are common. Avoid speculatively touching the next
     * scheduler/queue body. The caller validates that next object. */
    if (off==len)
        return 0;
    if (off>len || len-off<sizeof(struct dn_id))
        return -1;
    if (buf[off+offsetof(struct dn_id,type)]!=DN_FLOW &&
        sizeof(((struct dn_id *)0)->type)==1)
        return 0;
    /* Check complete flow groups. A different type can start another
     * scheduler. Consume only verified prefixes and locate the first
     * mismatch without aligned loads from kernel storage. */
    const size_t stride=sizeof(struct dn_flow);
    /* Build host-order constants from the ABI itself. Ignore subtype
     * and id as in the scalar decoder. Other layouts stay scalar. */
    const int packed=offsetof(struct dn_id,len)==0 &&
        offsetof(struct dn_id,type)==2 && sizeof(((struct dn_id *)0)->len)==2 &&
        sizeof(((struct dn_id *)0)->type)==1 && sizeof(struct dn_id)>=4;
    struct dn_id pattern={.len=sizeof(struct dn_flow),.type=DN_FLOW};
    struct dn_id fields={.len=UINT16_MAX,.type=UINT8_MAX};
    uint32_t expected,mask;
    memcpy(&expected,&pattern,sizeof(expected));
    memcpy(&mask,&fields,sizeof(mask));
    if (packed) {
        /* Common final single flow. The type was checked above, so
         * a malformed length here cannot belong to another object. */
        if (len-off==stride) {
            uint32_t word;
            memcpy(&word,buf+off,sizeof(word));
            if ((word^expected)&mask)
                return -1;
            *offset=len;
            return 0;
        }
        /* Retain the first eight-flow reduction of each quarter. On a
         * mixed block, descend to the first uncertain eighth without
         * reloading a verified prefix. No header after a boundary can
         * authorize a skip or change the error priority. */
        while (len-off>=64*stride) {
            const unsigned char *p=buf+off;
            if (p[offsetof(struct dn_id,type)]!=DN_FLOW) {
                *offset=off;
                return 0;
            }
            uint32_t first=flow_diff8(p,expected);
            uint32_t third=flow_diff8(p+16*stride,expected);
            uint32_t fifth=flow_diff8(p+32*stride,expected);
            uint32_t seventh=flow_diff8(p+48*stride,expected);
            uint32_t a=first|flow_diff8(p+8*stride,expected);
            uint32_t b=third|flow_diff8(p+24*stride,expected);
            uint32_t c=fifth|flow_diff8(p+40*stride,expected);
            uint32_t d=seventh|flow_diff8(p+56*stride,expected);
            if ((a|b|c|d)&mask) {
                if (!((a|b)&mask)) {
                    off+=32*stride;
                    a=c;
                    first=fifth;
                    third=seventh;
                }
                if (!(a&mask)) {
                    off+=16*stride;
                    first=third;
                }
                if (!(first&mask))
                    off+=8*stride;
                goto tail4;
            }
            off+=64*stride;
        }
        /* Fewer than 64 records remain. Keep the four-flow prefixes
         * so a mixed half-block can go straight to the pair decoder.
         * The second scheduler may begin at any of the 32 offsets. */
        if (len-off>=32*stride) {
            const unsigned char *p=buf+off;
            /* A second busy scheduler may follow an exact group.
             * Leave its header and validation to the outer decoder. */
            if (p[offsetof(struct dn_id,type)]!=DN_FLOW) {
                *offset=off;
                return 0;
            }
            uint32_t first=flow_diff4(p,expected);
            uint32_t third=flow_diff4(p+8*stride,expected);
            uint32_t fifth=flow_diff4(p+16*stride,expected);
            uint32_t seventh=flow_diff4(p+24*stride,expected);
            uint32_t a=first|flow_diff4(p+4*stride,expected);
            uint32_t b=third|flow_diff4(p+12*stride,expected);
            uint32_t c=fifth|flow_diff4(p+20*stride,expected);
            uint32_t d=seventh|flow_diff4(p+28*stride,expected);
            if ((a|b|c|d)&mask) {
                if (!((a|b)&mask)) {
                    off+=16*stride;
                    a=c;
                    first=fifth;
                    third=seventh;
                }
                if (!(a&mask)) {
                    off+=8*stride;
                    first=third;
                }
                if (!(first&mask))
                    off+=4*stride;
                goto tail2;
            }
            off+=32*stride;
        }
        /* At the tail a complete group is often followed by a scheduler
         * or queue. Avoid speculative header reads in its body. A short
         * final header must still fail, even after a long valid run. */
        if (off==len || (len-off>=sizeof(struct dn_id) &&
            buf[off+offsetof(struct dn_id,type)]!=DN_FLOW)) {
            *offset=off;
            return 0;
        }
        /* For a tail shorter than 32, reduce in quarters.
         * Skip only complete groups. The first different record may be
         * a valid scheduler or queue and belongs to the outer decoder. */
        if (len-off>=16*stride) {
            const unsigned char *p=buf+off;
            uint32_t a=flow_diff4(p,expected);
            uint32_t b=flow_diff4(p+4*stride,expected);
            uint32_t c=flow_diff4(p+8*stride,expected);
            uint32_t d=flow_diff4(p+12*stride,expected);
            if ((a|b|c|d)&mask) {
                /* Reuse the proven prefix, even when the next object
                 * begins inside a group. At most three flows remain
                 * before the first mismatch. */
                if (!((a|b)&mask)) {
                    off+=8*stride;
                    a=c;
                }
                if (!(a&mask))
                    off+=4*stride;
                goto tail2;
            }
            off+=16*stride;
            /* The next complete header may be a queue/scheduler.
             * Leave it intact for full validation by the caller. */
            if (len-off>=sizeof(struct dn_id) &&
                buf[off+offsetof(struct dn_id,type)]!=DN_FLOW) {
                *offset=off;
                return 0;
            }
        }
        /* At a group boundary, only consume a complete matching prefix.
         * Leave the first different type to the enclosing parser. */
        if (len-off>=8*stride) {
            uint32_t first=flow_diff4(buf+off,expected);
            uint32_t second=flow_diff4(buf+off+4*stride,expected);
            if ((first|second)&mask) {
                if (!(first&mask))
                    off+=4*stride;
                goto tail2;
            }
            off+=8*stride;
            /* The shared tail checks the next object exactly once. */
        }
tail4:
        /* A verified eight-flow prefix may stop exactly at the next
         * scheduler. Do not fetch three more strides from its body. */
        if (off==len || (len-off>=sizeof(struct dn_id) &&
            buf[off+offsetof(struct dn_id,type)]!=DN_FLOW)) {
            *offset=off;
            return 0;
        }
        if (len-off>=4*stride && !(flow_diff4(buf+off,expected)&mask)) {
            off+=4*stride;
            /* No lookahead into a following scheduler or queue. */
            if (off==len || (len-off>=sizeof(struct dn_id) &&
                buf[off+offsetof(struct dn_id,type)]!=DN_FLOW)) {
                *offset=off;
                return 0;
            }
        }
tail2:
        if (len-off>=2*stride) {
            uint32_t a,b;
            memcpy(&a,buf+off,sizeof(a));
            memcpy(&b,buf+off+stride,sizeof(b));
            /* End the common two-flow tail with one masked comparison.
             * Mixed tails still require ordered prefix validation. */
            if (len-off==2*stride && !(((a^expected)|(b^expected))&mask)) {
                *offset=len;
                return 0;
            }
            /* Consume the verified prefix once. A queue or scheduler
             * after an odd run belongs to the outer decoder. */
            if ((a^expected)&mask) {
                if (buf[off+offsetof(struct dn_id,type)]==DN_FLOW)
                    return -1;
                *offset=off;
                return 0;
            }
            off+=stride;
            if ((b^expected)&mask) {
                if (buf[off+offsetof(struct dn_id,type)]==DN_FLOW)
                    return -1;
                *offset=off;
                return 0;
            }
            off+=stride;
        }
        while (len-off>=sizeof(struct dn_id)) {
            uint32_t word;
            memcpy(&word,buf+off,sizeof(word));
            if ((word^expected)&mask) {
                if (buf[off+offsetof(struct dn_id,type)]==DN_FLOW)
                    return -1;
                break;
            }
            if (len-off<stride)
                return -1;
            off+=stride;
        }
        if (off!=len && len-off<sizeof(struct dn_id))
            return -1;
        *offset=off;
        return 0;
    }
    while (off<len) {
        struct dn_id h;
        if (len-off<sizeof(h))
            return -1;
        memcpy(&h,buf+off,sizeof(h));
        if (h.type!=DN_FLOW)
            break;
        if (h.len!=sizeof(struct dn_flow) || len-off<sizeof(struct dn_flow))
            return -1;
        off+=sizeof(struct dn_flow);
    }
    *offset=off;
    return 0;
}

/* Other schedulers must not claim either selected queue. Decode only
 * complete ID words, including on architectures requiring alignment.
 * Accumulate comparisons over blocks so compilers can vectorize the hot
 * loop. Bound work before rejecting a bad ID in a large unrelated list. */
static inline unsigned
child_block(const unsigned char *child,size_t n,const uint32_t queues[2])
{
    unsigned bad=0;
    for (size_t j=0;j<n;++j) {
        uint32_t q;
        memcpy(&q,child+j*sizeof(q),sizeof(q));
        bad|=(unsigned)(q-1u>=DN_MAX_ID-1u) |
             (unsigned)(q==queues[0]) | (unsigned)(q==queues[1]);
    }
    return bad;
}

static int
other_children(const unsigned char *child,size_t n,const uint32_t queues[2])
{
    while (n>=32) {
        if (child_block(child,32,queues))
            return -1;
        child+=32*sizeof(uint32_t);
        n-=32;
    }
    /* Leave at most seven scalar IDs even in short foreign lists. */
    while (n>=8) {
        if (child_block(child,8,queues))
            return -1;
        child+=8*sizeof(uint32_t);
        n-=8;
    }
    for (size_t j=0;j<n;++j) {
        uint32_t q;
        memcpy(&q,child+j*sizeof(q),sizeof(q));
        if (!q || q>=DN_MAX_ID || selected(q,queues)>=0)
            return -1;
    }
    return 0;
}

static inline int
plain_fq(const unsigned char *record)
{
    struct dn_sch sch;
    memcpy(&sch.flags,record+offsetof(struct dn_sch,flags),sizeof(sch.flags));
    memcpy(&sch.buckets,record+offsetof(struct dn_sch,buckets),sizeof(sch.buckets));
    return !sch.flags && !sch.buckets && sizeof(sch.name)>=sizeof("FQ_CODEL") &&
        memcmp(record+offsetof(struct dn_sch,name),"FQ_CODEL",sizeof("FQ_CODEL"))==0;
}

/* A selected link can have one internal FS, then exactly one FQ
 * scheduler and its single child. Check the entire fixed tail fits
 * before touching any offset. A flow run is validated separately. */
static inline int
selected_tail(const unsigned char *buf,size_t len,size_t *off,uint32_t id,uint32_t queue)
{
    const size_t width=sizeof(struct dn_sch)+sizeof(struct dn_id)+sizeof(uint32_t);
    size_t pos=*off;
    struct dn_id h;
    struct dn_sch sch;
    uint32_t q;
    if (pos>len || len-pos<width)
        return -1;
    memcpy(&h,buf+pos,sizeof(h));
    if (h.type==DN_FS) {
        if (h.len!=sizeof(struct dn_fs) || len-pos-width<sizeof(struct dn_fs))
            return -1;
        pos+=sizeof(struct dn_fs);
        memcpy(&h,buf+pos,sizeof(h));
    }
    if (h.type!=DN_SCH || h.len!=sizeof(sch))
        return -1;
    memcpy(&sch.sched_nr,buf+pos+offsetof(struct dn_sch,sched_nr),sizeof(sch.sched_nr));
    if (sch.sched_nr!=id || !plain_fq(buf+pos))
        return -1;
    const unsigned char *text=buf+pos+sizeof(sch);
    memcpy(&h,text,sizeof(h));
    if (h.type!=DN_TEXT || h.len!=sizeof(h)+sizeof(q))
        return -1;
    memcpy(&q,text+sizeof(h),sizeof(q));
    if (q!=queue)
        return -1;
    *off=pos+width;
    return 0;
}

/* Kernel copy_data_helper exports LINK, optional PROFILE/internal FS,
 * SCH, TEXT(child IDs), then FLOW instances for each scheduler. */
static int
scheduler_dump(const unsigned char *buf,size_t len,const uint32_t ids[2],
    const uint32_t queues[2],uint64_t rates[2])
{
    /* Both selected groups require a LINK, SCH and one child. At the
     * exact minimum size there is no room for any other record. Keep
     * the same field checks as for an occupied scheduler. */
    const size_t pair_size=sizeof(struct dn_id)+2*(sizeof(struct dn_link)+
        sizeof(struct dn_sch)+sizeof(struct dn_id)+sizeof(uint32_t));
    if (len<pair_size || header(buf,len,DN_SCH)!=0)
        return -1;
    /* Zero bandwidth is invalid, so each nonzero slot also marks a
     * selected link. A link can only be followed by a new link or EOF
     * after exactly one scheduler and its checked child list (phase 3). */
    uint64_t found[2]={0};
    uint32_t current=0;
    int phase=0,profile_seen=0,internal_seen=0;
    for (size_t off=sizeof(struct dn_id);off<len;) {
        struct dn_id h;
        if (next(buf,len,off,&h)!=0)
            return -1;
        switch (h.type) {
        case DN_LINK: {
            struct dn_link link;
            if ((phase!=0 && phase!=3) || h.len!=sizeof(link))
                return -1;
            memcpy(&link.link_nr,buf+off+offsetof(struct dn_link,link_nr),sizeof(link.link_nr));
            if (link.link_nr<=0 || (uint32_t)link.link_nr>=DN_MAX_ID)
                return -1;
            current=(uint32_t)link.link_nr;
            int i=selected(current,ids);
            if (i>=0) {
                memcpy(&link.bandwidth,buf+off+offsetof(struct dn_link,bandwidth),sizeof(link.bandwidth));
                memcpy(&link.delay,buf+off+offsetof(struct dn_link,delay),sizeof(link.delay));
                memcpy(&link.burst,buf+off+offsetof(struct dn_link,burst),sizeof(link.burst));
                if (found[i]!=0 || !link.bandwidth || link.delay || link.burst)
                    return -1;
                off+=sizeof(link);
                if (selected_tail(buf,len,&off,current,queues[i])!=0 ||
                    (len!=pair_size && flow_run(buf,len,&off)!=0))
                    return -1;
                found[i]=link.bandwidth;
                phase=3;
                continue;
            }
            if (len==pair_size)
                return -1;
            profile_seen=internal_seen=0;
            phase=1;
            break;
        }
        case DN_PROFILE:
            if (phase!=1 || profile_seen++)
                return -1;
            break;
        case DN_FS:
            if (phase!=1 || h.len!=sizeof(struct dn_fs) || internal_seen++)
                return -1;
            break;
        case DN_SCH: {
            struct dn_sch sch;
            if (phase!=1 || h.len!=sizeof(sch))
                return -1;
            /* The ABI can include a large flow mask. Read only the
             * fields we actually validate, including unselected names. */
            memcpy(&sch.sched_nr,buf+off+offsetof(struct dn_sch,sched_nr),sizeof(sch.sched_nr));
            const unsigned char *name=buf+off+offsetof(struct dn_sch,name);
            if (sch.sched_nr!=current)
                return -1;
            if (!memchr(name,0,sizeof(sch.name)))
                return -1;
            phase=2;
            break;
        }
        case DN_TEXT: {
            if (phase!=2 || (h.len-sizeof(h))%sizeof(uint32_t))
                return -1;
            size_t n=(h.len-sizeof(h))/sizeof(uint32_t);
            const unsigned char *child=buf+off+sizeof(h);
            if (other_children(child,n,queues)!=0)
                return -1;
            phase=3;
            off+=h.len;
            if (flow_run(buf,len,&off)!=0)
                return -1;
            continue;
        }
        default:
            return -1;
        }
        off+=h.len;
    }
    if (phase!=3 || !found[0] || !found[1])
        return -1;
    rates[0]=found[0];
    rates[1]=found[1];
    return 0;
}

/* Independent queue dump covers all user-visible flowsets, not just the
 * two expected ones. Reject an additional attachment to a selected scheduler. */
#define QUEUE_WIDTH 7u

/* Callers prove a complete record fits before decoding any fields. */
static inline int
queue_record(const unsigned char *record,const uint32_t ids[2],
    const uint32_t queues[2],int64_t *parameters,unsigned *seen)
{
    struct dn_fs fs;
    struct dn_id h;
    memcpy(&h,record,sizeof(h));
    if (h.type!=DN_FS || h.len!=sizeof(fs))
        return -1;
    /* Unselected queues need only two fields. Use their actual
     * ABI offsets and widths even for unaligned dump records. */
    memcpy(&fs.fs_nr,record+offsetof(struct dn_fs,fs_nr),sizeof(fs.fs_nr));
    memcpy(&fs.sched_nr,record+offsetof(struct dn_fs,sched_nr),sizeof(fs.sched_nr));
    if (!fs.fs_nr || fs.fs_nr>=DN_MAX_ID)
        return -1;
    int q=selected(fs.fs_nr,queues);
    /* Selected rows have exactly one valid parent. Still inspect
     * unrelated rows for additional children of either selected ID. */
    if (q<0)
        return selected(fs.sched_nr,ids)<0 ? 0:-1;
    if (fs.sched_nr!=ids[q])
        return -1;
    unsigned bit=1u<<(unsigned)q;
    if (*seen&bit)
        return -1;
    *seen|=bit;
    if (parameters) {
        memcpy(&fs.flags,record+offsetof(struct dn_fs,flags),sizeof(fs.flags));
        memcpy(&fs.qsize,record+offsetof(struct dn_fs,qsize),sizeof(fs.qsize));
        memcpy(&fs.buckets,record+offsetof(struct dn_fs,buckets),sizeof(fs.buckets));
        _Static_assert(sizeof(fs.par)>=3*sizeof(fs.par[0]),"short queue parameters");
        _Static_assert(sizeof(fs.plr)>=4*sizeof(fs.plr[0]),"short loss profile");
        memcpy(&fs.par,record+offsetof(struct dn_fs,par),3*sizeof(fs.par[0]));
        memcpy(&fs.plr,record+offsetof(struct dn_fs,plr),4*sizeof(fs.plr[0]));
        if (fs.flags&~(DN_QSIZE_BYTES|DN_NOERROR|DN_QHT_HASH) ||
            fs.qsize<=0 || fs.par[0]<-1 || fs.par[1]<-1 || fs.par[2]<-1)
            return -1;
        /* Exact zero in every loss field, without a loop or
         * summation that might cancel opposite values. */
        if ((fs.plr[0] | fs.plr[1] | fs.plr[2] | fs.plr[3])!=0)
            return -1;
        int64_t *r=parameters+q*QUEUE_WIDTH;
        r[0]=fs.qsize;
        r[1]=!!(fs.flags&DN_QSIZE_BYTES);
        r[2]=fs.buckets;
        r[3]=fs.par[0];
        r[4]=fs.par[1];
        r[5]=fs.par[2];
        r[6]=fs.flags;
    }
    return 0;
}

static int
queue_dump(const unsigned char *buf,size_t len,const uint32_t ids[2],
    const uint32_t queues[2],int64_t *parameters)
{
    const size_t pair_size=sizeof(struct dn_id)+2*sizeof(struct dn_fs);
    if (len<pair_size || header(buf,len,DN_FS)!=0)
        return -1;
    unsigned seen=0;
    /* Both selected queues are required. At exactly two record widths
     * no flow or unrelated record could be part of a valid response. */
    if (len==pair_size) {
        const unsigned char *first=buf+sizeof(struct dn_id);
        if (queue_record(first,ids,queues,parameters,&seen)!=0 ||
            queue_record(first+sizeof(struct dn_fs),ids,queues,parameters,&seen)!=0)
            return -1;
        return seen==3u ? 0:-1;
    }
    for (size_t off=sizeof(struct dn_id);off<len;) {
        if (len-off<sizeof(struct dn_fs) ||
            queue_record(buf+off,ids,queues,parameters,&seen)!=0)
            return -1;
        off+=sizeof(struct dn_fs);
        if (flow_run(buf,len,&off)!=0)
            return -1;
    }
    return seen==3u ? 0:-1;
}

static int
finish_dump(const uint64_t rates[2],const unsigned char *fs,size_t fslen,
    const uint32_t ids[2],const uint32_t queues[2],uint64_t out[2],int64_t *parameters)
{
    /* queue_dump succeeds only after filling both complete rows.
     * Failure never commits this private staging area. */
    int64_t rows[2*QUEUE_WIDTH];
    if (queue_dump(fs,fslen,ids,queues,parameters?rows:NULL)!=0)
        return -1;
    out[0]=rates[0];
    out[1]=rates[1];
    if (parameters)
        memcpy(parameters,rows,sizeof(rows));
    return 0;
}

EXPORT uint32_t asqm_topology_abi(void) { return 1; }

#ifdef ASQM_TOPOLOGY_FIXTURE
static int
decode(const unsigned char *sch,size_t schlen,const unsigned char *fs,size_t fslen,
    const uint32_t ids[2],const uint32_t queues[2],uint64_t out[2],int64_t *parameters)
{
    uint64_t rates[2];
    if (!out || !valid_ids(ids) || !valid_ids(queues) ||
        scheduler_dump(sch,schlen,ids,queues,rates)!=0)
        return -1;
    return finish_dump(rates,fs,fslen,ids,queues,out,parameters);
}

EXPORT int fixture_topology(const unsigned char *sch,size_t sl,
    const unsigned char *fs,size_t fl,const uint32_t ids[2],
    const uint32_t queues[2],uint64_t out[2])
{
    return decode(sch,sl,fs,fl,ids,queues,out,NULL);
}
EXPORT int fixture_shaper(const unsigned char *sch,size_t sl,
    const unsigned char *fs,size_t fl,const uint32_t ids[2],
    const uint32_t queues[2],uint64_t out[2],int64_t parameters[2*QUEUE_WIDTH])
{
    if (!parameters)
        return -1;
    return decode(sch,sl,fs,fl,ids,queues,out,parameters);
}
#endif
#if !defined(ASQM_TOPOLOGY_FIXTURE) || defined(ASQM_TOPOLOGY_IO_FIXTURE)
static int
get_dump(int fd,uint8_t subtype,unsigned char *buf,socklen_t *len)
{
    struct dn_id req={.len=sizeof(req),.type=DN_CMD_GET,
        .subtype=subtype,.id=DN_API_VERSION};
    memcpy(buf,&req,sizeof(req));
    *len=LIMIT;
    return getsockopt(fd,IPPROTO_IP,IP_DUMMYNET3,buf,len)==0 &&
        *len>sizeof(req) && *len<LIMIT-4096 ? 0:-1;
}

static int
read_shaper(uint32_t down,uint32_t up,uint32_t dq,uint32_t uq,uint64_t out[2],int64_t *parameters,uint64_t *fq,
    unsigned char *scratch)
{
#ifndef ASQM_BATCH
    if (fq)
        return -1;
#endif
    const uint32_t ids[2]={down,up},queues[2]={dq,uq};
    if (!out || !valid_ids(ids) || !valid_ids(queues))
        return -1;
    /* Keep one bounded scratch buffer. Never publish partial rates. */
    unsigned char *buf=scratch ? scratch : calloc(1,LIMIT);
    if (!buf)
        return -1;
    int result=-1;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd>=0) {
        socklen_t len=0, clear=LIMIT;
        uint64_t rates[2];
        if (get_dump(fd,DN_SCH,buf,&len)==0) {
            clear=len;
            if (scheduler_dump(buf,len,ids,queues,rates)==0) {
                memset(buf,0,len);
                clear=LIMIT;
                if (get_dump(fd,DN_FS,buf,&len)==0) {
                    clear=len;
                    /* Batch outputs are private staging arrays. Decode
                     * directly into them, with no second 14-field copy. */
                    result=fq ? queue_dump(buf,len,ids,queues,parameters) : 0;
                }
            }
        }
#ifdef ASQM_BATCH
        if (!result && fq)
            result=read_fq_fd(fd,down,up,fq);
#endif
        /* No partial publication on close failure. Never retry close. */
        if (close(fd)!=0)
            result=-1;
        if (!result) {
            if (fq)
                memcpy(out,rates,sizeof(rates));
            else
                result=finish_dump(rates,buf,len,ids,queues,out,parameters);
        }
        /* A complete dump bounds the dirty range even on decoder or
         * FQ failure. Unknown lengths still require clearing all pages. */
        if (scratch)
            memset(buf,0,clear);
    }
    if (!scratch)
        free(buf);
    return result;
}

EXPORT int
asqm_read_topology(uint32_t down,uint32_t up,uint32_t dq,uint32_t uq,uint64_t out[2])
{
    return read_shaper(down,up,dq,uq,out,NULL,NULL,NULL);
}

#ifdef ASQM_BATCH
EXPORT uint32_t asqm_batch_abi(void) { return 2; }

/* Four sequential reads on one descriptor. Publish only a complete pair. */
EXPORT int asqm_read_batch(uint32_t down,uint32_t up,uint32_t dq,uint32_t uq,
    uint64_t out[2],int64_t parameters[2*QUEUE_WIDTH],uint64_t fq[12],
    unsigned char *scratch,size_t capacity)
{
    uint64_t rates[2],params[12];
    int64_t queues[2*QUEUE_WIDTH];
    if (!out || !parameters || !fq || !scratch || capacity!=LIMIT ||
        read_shaper(down,up,dq,uq,rates,queues,params,scratch)!=0)
        return -1;
    memcpy(out,rates,sizeof(rates));
    memcpy(parameters,queues,sizeof(queues));
    memcpy(fq,params,sizeof(params));
    return 0;
}
#endif

EXPORT uint32_t asqm_shaper_abi(void) { return 1; }

EXPORT int
asqm_read_shaper(uint32_t down,uint32_t up,uint32_t dq,uint32_t uq,
    uint64_t out[2],int64_t parameters[2*QUEUE_WIDTH])
{
    if (!parameters)
        return -1;
    return read_shaper(down,up,dq,uq,out,parameters,NULL,NULL);
}
#endif
