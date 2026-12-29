/* Standalone sanitizer fixture. No sockets, privileges or appliance state. */
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
#include <stdint.h>
static int fake_open(int,int,int);
static int fake_get(int,int,int,void *,socklen_t *);
static int fake_close(int);
#define socket fake_open
#define getsockopt fake_get
#define close fake_close
#ifndef IP_DUMMYNET3
#define IP_DUMMYNET3 777
#endif
#define DN_API_VERSION 12500000u
#define ASQM_TOPOLOGY_IO_FIXTURE
#define ASQM_TOPOLOGY_FIXTURE
#include "../../contrib/experimental/native_topology_api.c"
#include <assert.h>
#undef socket
#undef getsockopt
#undef close

static unsigned reads,closes,fail;
static int fake_open(int family,int type,int proto)
{
    assert(family==AF_INET && type==(SOCK_RAW|SOCK_CLOEXEC) && proto==IPPROTO_RAW);
    return 42;
}
static int fake_close(int fd)
{
    assert(fd==42 && !closes);
    ++closes;
    return fail==3 ? -1 : 0;
}
static int fake_get(int fd,int level,int opt,void *buf,socklen_t *len)
{
    assert(fd==42 && level==IPPROTO_IP && opt==IP_DUMMYNET3 && *len==LIMIT);
    struct dn_id h;
    memcpy(&h,buf,sizeof(h));
    assert(h.id==DN_API_VERSION && h.type==DN_CMD_GET && reads<2);
    assert(h.subtype==(reads ? DN_FS : DN_SCH));
    if (++reads==fail)
        return -1;
    unsigned char *p=(unsigned char *)buf+sizeof(h);
    for (unsigned i=0;i<2;++i) {
        uint32_t child=100+i;
        if (h.subtype==DN_SCH) {
            struct dn_link l={.oid={.len=sizeof(l),.type=DN_LINK},.link_nr=10+i,.bandwidth=100+i};
            struct dn_sch s={.oid={.len=sizeof(s),.type=DN_SCH},.sched_nr=10+i,.name="FQ_CODEL"};
            struct dn_id t={.len=sizeof(t)+sizeof(child),.type=DN_TEXT};
            memcpy(p,&l,sizeof(l)); p+=sizeof(l);
            memcpy(p,&s,sizeof(s)); p+=sizeof(s);
            memcpy(p,&t,sizeof(t)); p+=sizeof(t);
            memcpy(p,&child,sizeof(child)); p+=sizeof(child);
        } else {
            struct dn_fs q={.oid={.len=sizeof(q),.type=DN_FS},.fs_nr=child,.sched_nr=10+i,.qsize=50+i};
            memcpy(p,&q,sizeof(q)); p+=sizeof(q);
        }
    }
    *len=h.id=(uint32_t)(p-(unsigned char *)buf);
    memcpy(buf,&h,sizeof(h));
    return 0;
}
static void io_bounds(void)
{
    for (fail=0;fail<=3;++fail) {
        reads=closes=0;
        uint64_t out[2]={7,8};
        int64_t rows[14];
        for (unsigned i=0;i<14;++i) rows[i]=-99;
        assert((asqm_read_shaper(10,11,100,101,out,rows)==0)==(fail==0));
        assert(closes==1 && reads==(fail==1 ? 1u : 2u));
        if (fail) {
            assert(out[0]==7 && out[1]==8);
            for (unsigned i=0;i<14;++i) assert(rows[i]==-99);
        } else {
            assert(out[0]==100 && out[1]==101 && rows[0]==50 && rows[7]==51);
        }
    }
}

static int
scalar(const unsigned char *p,size_t n,size_t *end)
{
    size_t off=*end;
    while (off<n) {
        struct dn_id h;
        if (n-off<sizeof(h))
            return -1;
        memcpy(&h,p+off,sizeof(h));
        if (h.type!=DN_FLOW)
            break;
        if (h.len!=sizeof(struct dn_flow) || n-off<h.len)
            return -1;
        off+=h.len;
    }
    *end=off;
    return 0;
}

static void
compare(const unsigned char *p,size_t n,size_t start)
{
    size_t a=start,b=start;
    int x=scalar(p,n,&a);
    int y=flow_run(p,n,&b);
    assert(x==y && a==b);
}

/* Exercise unaligned queue dumps, including a bad last record after a
 * complete first queue. No partially validated pair may escape. */
static void check_queues(const unsigned char *p,size_t n,int valid)
{
    const uint32_t ids[2]={10,20},queues[2]={100,200};
    const uint64_t rates[2]={155000000,30000000};
    uint64_t out[2]={91,92};
    int64_t rows[14];
    for (unsigned j=0;j<14;++j)
        rows[j]=-99;
    assert((finish_dump(rates,p,n,ids,queues,out,rows)==0)==valid);
    if (valid) {
        assert(out[0]==rates[0] && out[1]==rates[1]);
        assert(rows[0]==50 && rows[7]==51);
    } else {
        assert(out[0]==91 && out[1]==92);
        for (unsigned j=0;j<14;++j)
            assert(rows[j]==-99);
    }
}

static void queue_bounds(void)
{
    const struct dn_fs a={.oid={.len=sizeof(a),.type=DN_FS},
                          .fs_nr=100,.sched_nr=10,.qsize=50};
    const struct dn_fs b={.oid={.len=sizeof(b),.type=DN_FS},
                          .fs_nr=200,.sched_nr=20,.qsize=51};
    const size_t n=sizeof(struct dn_id)+2*sizeof(a);
    struct dn_id h={.len=sizeof(h),.type=DN_CMD_GET,.subtype=DN_FS,.id=n};
    unsigned char storage[1+sizeof(h)+3*sizeof(a)];
    unsigned char *p=storage+1;
    memcpy(p,&h,sizeof(h));
    memcpy(p+sizeof(h),&b,sizeof(b));
    memcpy(p+sizeof(h)+sizeof(b),&a,sizeof(a));
    check_queues(p,n,1);
    for (unsigned i=0;i<2;++i) {
        unsigned char *slot=p+sizeof(h)+i*sizeof(a);
        struct dn_fs good=i?a:b;
        for (unsigned t=0;t<5;++t) {
            struct dn_fs bad=good;
            if (t==0) bad.oid.len--;
            if (t==1) bad.oid.len++;
            if (t==2) bad.oid.type=0;
            if (t==3) bad.sched_nr=30;
            if (t==4) bad=i?b:a;
            memcpy(slot,&bad,sizeof(bad));
            check_queues(p,n,0);
        }
        memcpy(slot,&good,sizeof(good));
    }
    memcpy(p+sizeof(h),&a,sizeof(a));
    memcpy(p+sizeof(h)+sizeof(a),&b,sizeof(b));
    check_queues(p,n,1);
    memcpy(p+sizeof(h),&b,sizeof(b));
    memcpy(p+sizeof(h)+sizeof(b),&a,sizeof(a));
    for (size_t i=0;i<n;++i) {
        unsigned char *exact=malloc(i?i:1);
        assert(exact);
        memcpy(exact,p,i);
        check_queues(exact,i,0);
        free(exact);
    }
    h.id=n+sizeof(a);
    memcpy(p,&h,sizeof(h));
    for (unsigned i=0;i<4;++i) {
        struct dn_fs extra=i==0?a:b;
        if (i==2)
            extra.fs_nr=300;
        if (i==3)
            extra.sched_nr=30;
        memcpy(p+n,&extra,sizeof(extra));
        check_queues(p,h.id,0);
    }
    h.id=n;
    memcpy(p,&h,sizeof(h));
    for (unsigned i=0;i<4;++i) {
        struct dn_fs bad=a;
        bad.plr[i]=1;
        bad.plr[(i+1)%4]=-1;
        memcpy(p+sizeof(h)+sizeof(b),&bad,sizeof(bad));
        check_queues(p,n,0);
    }
}

static void child_bounds(void)
{
    const uint32_t queues[2]={100,200};
    const uint32_t bad[]={0,DN_MAX_ID,UINT32_MAX,100,200};
    for (size_t n=0;n<=65;++n) {
        unsigned char *base=calloc(1,1+n*sizeof(uint32_t));
        assert(base);
        unsigned char *p=base+1;
        for (size_t i=0;i<n;++i) {
            uint32_t q=i%2?1:DN_MAX_ID-1;
            memcpy(p+4*i,&q,sizeof(q));
        }
        assert(other_children(p,n,queues)==0);
        for (size_t i=0;i<n;++i) {
            uint32_t saved;
            memcpy(&saved,p+4*i,sizeof(saved));
            for (size_t j=0;j<sizeof(bad)/sizeof(*bad);++j) {
                memcpy(p+4*i,&bad[j],sizeof(saved));
                assert(other_children(p,n,queues)==-1);
            }
            memcpy(p+4*i,&saved,sizeof(saved));
        }
        free(base);
    }
}

/* Deliberately unaligned. Put every truncated prefix immediately
 * against the end of its allocation so ASan can see speculative reads. */
static void selected_bounds(int internal)
{
    const struct dn_fs fs={.oid={.len=sizeof(fs),.type=DN_FS}};
    const struct dn_sch sch={.oid={.len=sizeof(sch),.type=DN_SCH},
                            .sched_nr=10000,.name="FQ_CODEL"};
    const uint32_t q=10000;
    const struct dn_id text={.len=sizeof(text)+sizeof(q),.type=DN_TEXT};
    unsigned char data[sizeof(fs)+sizeof(sch)+sizeof(text)+sizeof(q)];
    size_t n=0;
    if (internal) {
        memcpy(data,&fs,sizeof(fs));
        n+=sizeof(fs);
    }
    memcpy(data+n,&sch,sizeof(sch));
    n+=sizeof(sch);
    memcpy(data+n,&text,sizeof(text));
    n+=sizeof(text);
    memcpy(data+n,&q,sizeof(q));
    n+=sizeof(q);
    for (size_t size=0;size<=n;++size) {
        unsigned char *p=malloc(size+1);
        assert(p);
        memcpy(p+1,data,size);
        size_t off=1;
        assert((selected_tail(p,size+1,&off,10000,q)==0)==(size==n));
        assert(off==(size==n?n+1:1));
        off=1;
        assert(selected_tail(p,size+1,&off,10000,10001)==-1 && off==1);
        free(p);
    }
}

int main(void)
{
    io_bounds();
    child_bounds();
    queue_bounds();
    selected_bounds(0);
    selected_bounds(1);
    const struct dn_id h={.len=sizeof(struct dn_flow),.type=DN_FLOW};
    const size_t stride=sizeof(struct dn_flow);
    const size_t count=32768,bytes=count*stride;
    unsigned char *large=malloc(bytes+1);
    assert(large);
    memset(large,0xff,bytes+1);
    for (size_t j=0;j<count;++j)
        memcpy(large+1+j*stride,&h,sizeof(h));
    compare(large,bytes+1,1);
    compare(large,bytes,1);
    /* A later malformed flow must not displace a scheduler boundary
     * in any earlier eighth. Reverse the faults to test error priority. */
    for (size_t j=0;j<255;++j) {
        struct dn_id next=h,short_flow=h;
        next.type=DN_SCH;
        --short_flow.len;
        unsigned char *pos=large+1+j*stride;
        for (unsigned order=0;order<2;++order) {
            memcpy(pos,order?&next:&short_flow,sizeof(h));
            memcpy(pos+stride,order?&short_flow:&next,sizeof(h));
            compare(large,1+256*stride,1);
            /* Force the 32-record tail both directly and after
             * complete 64-record chunks, including a split pair. */
            if (j<32)
                compare(large,1+32*stride,1);
            if (j<63)
                compare(large,1+63*stride,1);
            if (j<224)
                compare(large,1+224*stride,1);
        }
        memcpy(pos,&h,sizeof(h));
        memcpy(pos+stride,&h,sizeof(h));
    }
    const size_t indices[]={0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,47,48,55,56,62,63,64,65,95,96,127,128,129,4095,8192,count-2,count-1};
    for (size_t j=0;j<sizeof(indices)/sizeof(indices[0]);++j) {
        unsigned char *pos=large+1+indices[j]*stride;
        struct dn_id bad=h;
        bad.len--;
        memcpy(pos,&bad,sizeof(bad));
        compare(large,bytes+1,1);
        bad=h;
        if (indices[j]<8)
            compare(large,8*stride+1,1);
        if (indices[j]<16)
            compare(large,16*stride+1,1);
        bad.type=DN_SCH;
        memcpy(pos,&bad,sizeof(bad));
        compare(large,bytes+1,1);
        if (indices[j]<8)
            compare(large,8*stride+1,1);
        if (indices[j]<16)
            compare(large,16*stride+1,1);
        memcpy(pos,&h,sizeof(h));
    }
    /* Exercise every quarter, including adjacent malformed headers in
     * the following group. The first non-flow must always win. */
    for (size_t j=0;j<128;++j) {
        unsigned char *pos=large+1+j*stride;
        struct dn_id stop=h,bad=h;
        stop.type=DN_SCH;
        bad.len--;
        memcpy(pos,&stop,sizeof(stop));
        memcpy(pos+stride,&bad,sizeof(bad));
        compare(large,bytes+1,1);
        memcpy(pos,&bad,sizeof(bad));
        compare(large,bytes+1,1);
        memcpy(pos,&h,sizeof(h));
        memcpy(pos+stride,&h,sizeof(h));
    }
    free(large);
    for (size_t shift=0;shift<8;++shift) {
        size_t end=shift+129*stride;
        unsigned char *p=calloc(1,end);
        assert(p);
        for (size_t off=shift;off<end;off+=stride)
            memcpy(p+off,&h,sizeof(h));
        for (size_t n=shift;n<=end;++n) {
            unsigned char *exact=malloc(n?n:1);
            assert(exact);
            memcpy(exact,p,n);
            compare(exact,n,shift);
            free(exact);
        }
        for (size_t off=shift;off<end;off+=stride)
            for (size_t i=0;i<sizeof(h);++i)
                for (unsigned bit=1;bit<256;bit<<=1) {
                    p[off+i]^=bit;
                    compare(p,end,shift);
                    p[off+i]^=bit;
                }
        free(p);
    }
    return 0;
}
