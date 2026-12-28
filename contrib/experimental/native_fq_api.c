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
fq_decode(const struct dn_extra_parms *ep,size_t len,uint32_t id,uint64_t out[6])
{
    if (!ep || !out || !id || id>=DN_MAX_ID || len!=sizeof(*ep) ||
        ep->oid.len!=sizeof(*ep) || ep->oid.type!=DN_CMD_GET ||
        ep->oid.subtype!=DN_SCH_PARAMS || ep->oid.id!=DN_API_VERSION ||
        ep->nr!=id || memcmp(ep->name,"FQ_CODEL",sizeof("FQ_CODEL"))!=0)
        return -1;
    /* Kernel FQ-CoDel bounds, integer microseconds and ECN bit. */
    if (ep->par[0]<1 || ep->par[0]>5000000 ||
        ep->par[1]<1 || ep->par[1]>100000000 ||
        ep->par[2]<0 || ep->par[2]>1 ||
        ep->par[3]<1 || ep->par[3]>9000 ||
        ep->par[4]<1 || ep->par[4]>20480 ||
        ep->par[5]<1 || ep->par[5]>65536)
        return -1;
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
    return fq_decode(&ep,len,id,out);
}
#else
/* Caller owns staging. Never expose a partial pair. */
static int read_fq_fd(int fd,uint32_t first,uint32_t second,uint64_t out[12])
{
    if (!out || !first || !second || first==second ||
        first>=DN_MAX_ID || second>=DN_MAX_ID)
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
            fq_decode(&ep,len,ids[i],out+6*i)!=0)
            return -1;
    }
    return 0;
}

EXPORT int asqm_read_fq(uint32_t first,uint32_t second,uint64_t out[12])
{
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd<0)
        return -1;
    uint64_t rows[12];
    int result=out ? read_fq_fd(fd,first,second,rows) : -1;
    if (!result)
        memcpy(out,rows,sizeof(rows));
    close(fd);
    return result;
}
#endif
