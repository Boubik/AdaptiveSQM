/* Exercise the same decode path with deliberately unaligned input. */
/* Run the production pair reader against deterministic local I/O. */
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
#include <assert.h>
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
#define ASQM_FQ_IO_FIXTURE
#define ASQM_FQ_FIXTURE
#include "../../contrib/experimental/native_fq_api.c"
#include <assert.h>

#undef socket
#undef getsockopt
#undef close

static unsigned opens,reads,closes,fail_at,fault;
static int fake_open(int family,int type,int proto)
{
    assert(family==AF_INET && type==(SOCK_RAW|SOCK_CLOEXEC) && proto==IPPROTO_RAW);
    ++opens;
    return fault==5 ? -1 : 42;
}
static int fake_close(int fd)
{
    assert(fd==42);
    ++closes;
    return fault==14 ? -1 : 0;
}
static int fake_get(int fd,int level,int option,void *buffer,socklen_t *length)
{
    struct dn_extra_parms *ep=buffer;
    assert(fd==42 && level==IPPROTO_IP && option==IP_DUMMYNET3 && *length==sizeof(*ep));
    assert(ep->oid.len==sizeof(*ep) && ep->oid.type==DN_CMD_GET);
    assert(ep->oid.subtype==DN_SCH_PARAMS && ep->oid.id==DN_API_VERSION);
    assert(reads<2 && ep->nr==10000+reads && !ep->name[0]);
    for (unsigned j=0;j<6;++j) assert(ep->par[j]==0);
    ++reads;
    memcpy(ep->name,"FQ_CODEL",sizeof("FQ_CODEL"));
    ep->par[0]=5000+(fault>=10 ? 1 : reads);
    ep->par[1]=100000;
    ep->par[2]=1;
    ep->par[3]=1492;
    ep->par[4]=ep->par[5]=1024;
    if (reads==fail_at) {
        if (fault==1) return -1;
        if (fault==2) --*length;
        if (fault==3) ep->nr^=1;
        if (fault==4) ep->par[5]=65537;
        if (fault==6) ep->par[2]=-1;
        if (fault==7) ep->name[8]='x';
        if (fault==8) ep->oid.id^=1;
        if (fault==9) ep->par[0]=INT64_MIN;
        if (fault==11) ep->nr=0;
        if (fault==12) ep->oid.subtype=0;
        if (fault==13) ep->par[5]=-1;
    }
    return 0;
}
static void pair_checks(void)
{
    uint64_t out[12];
    assert(asqm_read_fq(1,1,out)!=0 && asqm_read_fq(0,2,out)!=0);
    assert(asqm_read_fq(1,DN_MAX_ID,out)!=0 && asqm_read_fq(1,2,NULL)!=0);
    assert(opens==0);
    for (fail_at=1;fail_at<=2;++fail_at) {
        for (fault=0;fault<=14;++fault) {
            opens=reads=closes=0;
            memset(out,0xff,sizeof(out));
            int valid=fault==0 || fault==10;
            assert((asqm_read_fq(10000,10001,out)==0)==valid);
            assert(opens==1 && closes==(fault!=5));
            assert(reads==(fault==5 ? 0 : (valid || fault==14) ? 2 : fail_at));
            if (!valid) {
                for (unsigned i=0;i<12;++i) assert(out[i]==UINT64_MAX);
            } else {
                assert(out[0]==5001 && out[6]==(fault==10 ? 5001u : 5002u) && out[11]==1024);
            }
        }
    }
}

static void check(struct dn_extra_parms ep,size_t length,uint32_t id,int valid)
{
    unsigned char bytes[sizeof(ep)+1];
    uint64_t out[6];
    memcpy(bytes+1,&ep,sizeof(ep));
    memset(out,0xff,sizeof(out));
    assert((fixture_fq(bytes+1,length,id,out)==0)==valid);
    for (unsigned j=0;j<6;++j)
        assert(out[j]==(valid ? (uint64_t)ep.par[j] : UINT64_MAX));
}

int main(void)
{
    pair_checks();
    const struct dn_extra_parms good={
        .oid={sizeof(good),DN_CMD_GET,DN_SCH_PARAMS,DN_API_VERSION},
        .nr=10000,.name="FQ_CODEL",.par={5000,100000,1,1492,1024,1024}
    };
    const int64_t hi[]={5000000,100000000,1,9000,20480,65536};
    for (size_t n=0;n<=sizeof(good)+1;++n)
        check(good,n,good.nr,n==sizeof(good));
    check(good,sizeof(good),10001,0);
    for (unsigned i=0;i<6;++i) {
        struct dn_extra_parms ep=good;
        int64_t lo=i==2 ? 0 : 1;
        int64_t values[]={lo,hi[i],lo-1,hi[i]+1,INT64_MIN,INT64_MAX};
        for (unsigned j=0;j<6;++j) {
            ep.par[i]=values[j];
            check(ep,sizeof(ep),ep.nr,j<2);
        }
    }
    for (size_t i=0;i<sizeof("FQ_CODEL");++i) {
        struct dn_extra_parms ep=good;
        ep.name[i]^=1;
        check(ep,sizeof(ep),ep.nr,0);
    }
    return 0;
}
