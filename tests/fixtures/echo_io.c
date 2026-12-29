/* Compile the actual bounded transport with deterministic kernel calls. */
#include <sys/types.h>
#include <sys/socket.h>
#include <time.h>
#include <poll.h>
#include <errno.h>
#include <string.h>
static int scenario, reads, sends, polls;
static long ns;
static int interruptions;
static unsigned char requests[3][64];
void fixture_reset(int mode) { scenario=mode; interruptions=ns=reads=sends=polls=0; }
int fixture_sends(void) { return sends; }
int fixture_polls(void) { return polls; }
int fixture_reads(void) { return reads; }
static int fake_clock(clockid_t id,struct timespec *ts)
{
    if (id!=CLOCK_MONOTONIC) return -1;
    ts->tv_sec=0;
    ts->tv_nsec=(ns+=100000);
    return 0;
}
static ssize_t fake_send(int fd,const void *data,size_t len,int flags)
{
    if (fd!=10+sends || flags!=MSG_DONTWAIT || len!=64) { errno=EINVAL; return -1; }
    if (scenario==1 && sends==1) { errno=ENOBUFS; return -1; }
    if ((scenario==7 && sends==1 && !interruptions++) || scenario==11 ||
        (scenario==13 && sends==0 && !interruptions++)) { errno=EINTR; return -1; }
    if (scenario==14) return 32;
    memcpy(requests[sends++],data,len);
    return 64;
}
static int fake_poll(struct pollfd *p,nfds_t n,int ms)
{
    if (sends!=3 || n!=3 || ms<1 || ms>850) { errno=EINVAL; return -1; }
    if (scenario==2) return 0;
    if (scenario==3) ns=850000000;
    ++polls;
    if ((scenario==8 && polls==1) || scenario==10 || scenario==12 ||
        (scenario==13 && polls<=2)) {
        if (scenario==12) ns=850000000;
        if (scenario==8) ns+=100000000;
        errno=EINTR; return -1;
    }
    if (scenario==8 && ms>750) { errno=EINVAL; return -1; }
    for (unsigned i=0;i<3;i++)
        p[i].revents=scenario==4 && polls>1 && i!=2 ? 0:POLLIN;
    if ((scenario==18 || scenario==19) && polls==2) {
        if (p[0].events || p[1].events || p[2].events!=POLLIN) {
            errno=EINVAL; return -1;
        }
        /* Include stale readiness for matched slots. Errors still win. */
        if (scenario==19) p[0].revents=POLLERR;
    }
    if (scenario==15) p[2].revents=POLLNVAL;
    if (scenario==16) p[2].revents=POLLHUP;
    if (scenario==17 || (scenario>=20 && scenario<=24)) p[2].revents=POLLERR;
    if (scenario==25) ns=0;
    if (scenario==26) { ns=850000000; p[1].revents=POLLHUP; }
    if (scenario==27 && polls==2) ns=850000000;
    return scenario==4 && polls>1 ? 1:3;
}
static ssize_t fake_recv(int fd,void *buf,size_t len,int flags)
{
    int i=fd-10;
    if (i<0 || i>=3 || flags!=MSG_DONTWAIT || len<124) { errno=EINVAL; return -1; }
    ++reads;
    if ((scenario==9 && reads==2) || scenario==13) { errno=EINTR; return -1; }
    if (scenario==5) { errno=EAGAIN; return -1; }
    unsigned char *p=buf;
    memset(p,0,124);
    p[0]=0x4f; p[3]=124; p[9]=1;
    p[12]=198; p[13]=51; p[14]=100; p[15]=1+i;
    p[16]=192; p[18]=2; p[19]=10;
    memcpy(p+64,requests[i]+4,60);
    unsigned sum=0;
    for (int j=64;j<124;j+=2) sum+=256*p[j]+p[j+1];
    while (sum>>16) sum=(sum&65535)+(sum>>16);
    p[62]=(~sum)>>8; p[63]=~sum;
    if ((scenario==4 || scenario==27 || ((scenario==18 || scenario==19) && polls==1)) && i==2) p[123]^=1;
    if (scenario==6 && polls==1) p[(int[]){6,15,67}[i]]^=1;
    /* Corrupt one ICMP byte before a valid retry, including checksum. */
    if (scenario>=100 && scenario<164 && polls==1) p[60+scenario-100]^=1;
    /* Valid prefix with an extra byte on the first receive pass. */
    if (scenario==28 && polls==1 && len>124) {
        p[124]=0;
        return 125;
    }
    return 124;
}
#define clock_gettime fake_clock
#define send fake_send
#define recv fake_recv
static int fake_error(int fd,int level,int opt,void *value,socklen_t *len)
{
    if (fd!=12 || level!=SOL_SOCKET || opt!=SO_ERROR || *len!=sizeof(int))
        return -1;
    *(int *)value=scenario==20 ? EHOSTUNREACH : scenario==21 ? ENOBUFS :
                  scenario==22 ? ECONNREFUSED : scenario==23 ? EMSGSIZE : 0;
    if (scenario==22) *len=1;
    if (scenario==24) { errno=ENOBUFS; return -1; }
    return 0;
}
#define getsockopt fake_error
#define poll fake_poll
#include "../../contrib/experimental/native_echo_api.c"
