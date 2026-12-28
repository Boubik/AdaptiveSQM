/* Exercise the same decode path with deliberately unaligned input. */
#define ASQM_FQ_FIXTURE
#include "../../contrib/experimental/native_fq_api.c"
#include <assert.h>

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
