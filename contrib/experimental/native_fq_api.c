/* Read-only FQ-CoDel parameter observation; measurement only. */
#ifdef ASQM_FQ_FIXTURE
#include "native_fq_fixture.h"
#else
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
#include <string.h>
#include <unistd.h>
#define EXPORT __attribute__((visibility("default")))

_Static_assert(sizeof(struct dn_extra_parms)<=UINT16_MAX,"FQ reply exceeds dn_id length");
_Static_assert(sizeof(((struct dn_extra_parms *)0)->name)>=sizeof("FQ_CODEL"),"short FQ name");
_Static_assert(sizeof(((struct dn_extra_parms *)0)->par)>=
               6*sizeof(((struct dn_extra_parms *)0)->par[0]),"short FQ parameters");

static int
fq_decode(const struct dn_extra_parms *ep,size_t len,uint32_t id,uint64_t out[6],
          const uint64_t *verified)
{
    if (!ep || !out || !id || id>=DN_MAX_ID || len!=sizeof(*ep) ||
        ep->oid.len!=sizeof(*ep) || ep->oid.type!=DN_CMD_GET ||
        ep->oid.subtype!=DN_SCH_PARAMS || ep->oid.id!=DN_API_VERSION ||
        ep->nr!=id || memcmp(ep->name,"FQ_CODEL",sizeof("FQ_CODEL"))!=0)
        return -1;
    /* Check the second envelope independently. Only the six already
     * bounded parameters of this same pair may be shared. */
    if (verified && sizeof(ep->par[0])==sizeof(*out) &&
        memcmp(ep->par,verified,6*sizeof(*out))==0) {
        memcpy(out,verified,6*sizeof(*out));
        return 0;
    }
    /* Unsigned subtraction folds each inclusive range into a single
     * upper bound. Zero wraps for one-based fields, negatives convert
     * above the maximum even for INT64_MIN. No signed overflow. */
    if ((uint64_t)ep->par[0]-1u>=5000000u ||
        (uint64_t)ep->par[1]-1u>=100000000u ||
        (uint64_t)ep->par[2]>1u ||
        (uint64_t)ep->par[3]-1u>=9000u ||
        (uint64_t)ep->par[4]-1u>=20480u ||
        (uint64_t)ep->par[5]-1u>=65536u)
        return -1;
    /* Positive bounded values have the same object representation in
     * signed and unsigned 64-bit slots. Avoid a field conversion loop
     * on that ABI, retaining the conversion for narrower kernel slots. */
    if (sizeof(ep->par[0])==sizeof(*out))
        memcpy(out,ep->par,6*sizeof(*out));
    else
        for (unsigned i=0;i<6;++i)
            out[i]=(uint64_t)ep->par[i];
    return 0;
}

EXPORT uint32_t asqm_fq_abi(void) { return 1; }

#ifdef ASQM_FQ_FIXTURE
EXPORT int fixture_fq(const unsigned char *buf,size_t len,uint32_t id,uint64_t out[6])
{
    struct dn_extra_parms ep;
    if (!buf || len!=sizeof(ep))
        return -1;
    memcpy(&ep,buf,sizeof(ep));
    return fq_decode(&ep,len,id,out,NULL);
}
#endif
#if !defined(ASQM_FQ_FIXTURE) || defined(ASQM_FQ_IO_FIXTURE)
static inline int fq_pair_valid(uint32_t first,uint32_t second)
{
    return first && second && first!=second && first<DN_MAX_ID && second<DN_MAX_ID;
}

/* Caller owns staging. Never expose a partial pair. */
static int read_fq_fd(int fd,uint32_t first,uint32_t second,uint64_t out[12])
{
    if (fd<0 || !out || !fq_pair_valid(first,second))
        return -1;
    uint32_t ids[2]={first,second};
    for (unsigned i=0;i<2;++i) {
        struct dn_extra_parms ep={0};
        ep.oid.len=sizeof(ep);
        ep.oid.type=DN_CMD_GET;
        ep.oid.subtype=DN_SCH_PARAMS;
        ep.oid.id=DN_API_VERSION;
        ep.nr=ids[i];
        socklen_t len=sizeof(ep);
        if (getsockopt(fd,IPPROTO_IP,IP_DUMMYNET3,&ep,&len)!=0 ||
            fq_decode(&ep,len,ids[i],out+6*i,i ? out : NULL)!=0)
            return -1;
    }
    return 0;
}

EXPORT int asqm_read_fq(uint32_t first,uint32_t second,uint64_t out[12])
{
    if (!out || !fq_pair_valid(first,second))
        return -1;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd<0)
        return -1;
    uint64_t rows[12];
    int result=read_fq_fd(fd,first,second,rows);
    /* Do not retry close on a possibly recycled descriptor. */
    if (close(fd)!=0)
        return -1;
    if (!result)
        memcpy(out,rows,sizeof(rows));
    return result;
}
#endif
