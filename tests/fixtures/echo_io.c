/* Compile the actual bounded transport with deterministic kernel calls. */
#include <sys/types.h>
#include <sys/socket.h>
#include <time.h>
#include <poll.h>
#include <errno.h>
#include <string.h>
static int scenario, reads, sends, polls;
static long ns;
static unsigned char requests[3][64];
void fixture_reset(int mode) { scenario=mode; ns=reads=sends=polls=0; }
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
    memcpy(requests[sends++],data,len);
    return 64;
}
static int fake_poll(struct pollfd *p,nfds_t n,int ms)
{
    if (sends!=3 || n!=3 || ms<1 || ms>850) { errno=EINVAL; return -1; }
    if (scenario==2) return 0;
    if (scenario==3) ns=850000000;
    ++polls;
    for (unsigned i=0;i<3;i++)
        p[i].revents=scenario==4 && polls>1 && i!=2 ? 0:POLLIN;
    return scenario==4 && polls>1 ? 1:3;
}
static ssize_t fake_recv(int fd,void *buf,size_t len,int flags)
{
    int i=fd-10;
    if (i<0 || i>=3 || flags!=MSG_DONTWAIT || len<124) { errno=EINVAL; return -1; }
    ++reads;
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
    if (scenario==4 && i==2) p[123]^=1;
    if (scenario==6 && polls==1) p[(int[]){6,15,67}[i]]^=1;
    return 124;
}
#define clock_gettime fake_clock
#define send fake_send
#define recv fake_recv
#define poll fake_poll
#include "../../contrib/experimental/native_echo_api.c"
