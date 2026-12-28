/* Standalone sanitizer fixture. No sockets, privileges or appliance state. */
#define ASQM_TOPOLOGY_FIXTURE
#include "../../contrib/experimental/native_topology_api.c"
#include <assert.h>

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

int main(void)
{
    const struct dn_id h={.len=sizeof(struct dn_flow),.type=DN_FLOW};
    const size_t stride=sizeof(struct dn_flow);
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
