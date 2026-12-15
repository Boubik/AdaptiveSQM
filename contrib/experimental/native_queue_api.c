/* Experimental exact selected queue configuration. Fixed read-only DN_FS dump. */
#ifdef ASQM_QUEUE_FIXTURE
#include "native_queue_fixture.h"
#else
#include <sys/param.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <net/if.h> /* Match the verified topology and FQ-CoDel header dependencies. */
#include <netinet/in.h>
#include <netinet/ip_fw.h>
#include <netinet/ip_dummynet.h>
#endif
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define EXPORT __attribute__((visibility("default")))
#define LIMIT (1024u*1024u)
#define WIDTH 7u

static int valid_pair(const uint32_t p[2])
{
    return p && p[0] && p[1] && p[0]<DN_MAX_ID &&
        p[1]<DN_MAX_ID && p[0]!=p[1];
}
static int selected(uint32_t v,const uint32_t p[2])
{
    return v==p[0]?0:v==p[1]?1:-1;
}
static int decode(const unsigned char *buf,size_t len,const uint32_t ids[2],
    const uint32_t queues[2],int64_t out[2*WIDTH])
{
    struct dn_id h;
    if (!buf || !out || !valid_pair(ids) || !valid_pair(queues) ||
        len<sizeof(h) || len>LIMIT)
        return -1;
    memcpy(&h,buf,sizeof(h));
    if (h.type!=DN_CMD_GET || h.subtype!=DN_FS || h.len!=sizeof(h) ||
        h.id<len || h.id>LIMIT)
        return -1;
    int64_t rows[2*WIDTH]={0};
    unsigned seen[2]={0};
    int have_fs=0;
    for (size_t off=sizeof(h);off<len;) {
        if (len-off<sizeof(h))
            return -1;
        memcpy(&h,buf+off,sizeof(h));
        if (h.len<sizeof(h) || h.len>len-off)
            return -1;
        if (h.type==DN_FS) {
            struct dn_fs fs;
            if (h.len!=sizeof(fs))
                return -1;
            memcpy(&fs,buf+off,sizeof(fs));
            if (!fs.fs_nr || fs.fs_nr>=DN_MAX_ID)
                return -1;
            int q=selected(fs.fs_nr,queues),s=selected(fs.sched_nr,ids);
            if (q!=s)
                return -1;
            if (q>=0) {
                /* Only plain unmasked droptail queues; scheduler FQ-CoDel
                 * is verified separately. Never infer unsupported flags. */
                if (++seen[q]!=1 || fs.flags&~(DN_QSIZE_BYTES|DN_NOERROR|DN_QHT_HASH) ||
                    fs.qsize<=0 || fs.par[0]<-1 || fs.par[1]<-1 || fs.par[2]<-1)
                    return -1;
                for (unsigned i=0;i<4;++i)
                    if (fs.plr[i]!=0)
                        return -1;
                int64_t *r=rows+q*WIDTH;
                r[0]=fs.qsize;
                r[1]=!!(fs.flags&DN_QSIZE_BYTES);
                r[2]=fs.buckets;
                r[3]=fs.par[0];
                r[4]=fs.par[1];
                r[5]=fs.par[2];
                r[6]=fs.flags;
            }
            have_fs=1;
        } else if (h.type!=DN_FLOW || !have_fs || h.len!=sizeof(struct dn_flow))
            return -1;
        off+=h.len;
    }
    if (seen[0]!=1 || seen[1]!=1)
        return -1;
    memcpy(out,rows,sizeof(rows));
    return 0;
}
EXPORT uint32_t asqm_queue_abi(void) { return 1; }
#ifdef ASQM_QUEUE_FIXTURE
EXPORT int fixture_queues(const unsigned char *buf,size_t len,const uint32_t ids[2],
    const uint32_t queues[2],int64_t out[2*WIDTH])
{
    return decode(buf,len,ids,queues,out);
}
#else
EXPORT int asqm_read_queues(uint32_t down,uint32_t up,uint32_t dq,uint32_t uq,
    int64_t out[2*WIDTH])
{
    const uint32_t ids[2]={down,up},queues[2]={dq,uq};
    if (!out || !valid_pair(ids) || !valid_pair(queues))
        return -1;
    unsigned char *buf=calloc(1,LIMIT);
    if (!buf)
        return -1;
    struct dn_id req={.len=sizeof(req),.type=DN_CMD_GET,.subtype=DN_FS,.id=DN_API_VERSION};
    memcpy(buf,&req,sizeof(req));
    int result=-1;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd>=0) {
        socklen_t len=LIMIT;
        if (getsockopt(fd,IPPROTO_IP,IP_DUMMYNET3,buf,&len)==0 && len<LIMIT-4096)
            result=decode(buf,len,ids,queues,out);
        close(fd);
    }
    free(buf);
    return result;
}
#endif
