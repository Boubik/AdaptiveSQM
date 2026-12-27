/* Read-only IP_FW_XGET static shaping reference inventory.
 * Experimental selected plain queue matches. No write authorization.
 */
#ifdef ASQM_RULE_FIXTURE
#include "native_rule_fixture.h"
#else
#include <sys/types.h>
#include <sys/socket.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/ip_fw.h>
#endif
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define EXPORT __attribute__((visibility("default")))
#define LIMIT (4u*1024u*1024u)
#define ROWS 4096u
#define WIDTH 5u

struct expected_rule {
    uint32_t number, queue, pipe;
    char name[16], comment[84];
};

/* Called only after the general instruction walk validated each length.
 * Accept exactly a literal direction, via, comment and final queue action. */
static int
plain_queue(const unsigned char *cmd, const struct ip_fw_rule *r,
    const struct expected_rule *want, unsigned up)
{
    unsigned seen=0;
    if (r->rulenum!=want->number || r->act_ofs+1!=r->cmd_len ||
        !want->name[0] || !want->comment[0] ||
        !memchr(want->name,0,sizeof(want->name)) ||
        !memchr(want->comment,0,sizeof(want->comment)))
        return -1;
    for (unsigned w=0; w<r->act_ofs;) {
        const unsigned char *p=cmd+4*w;
        ipfw_insn op;
        memcpy(&op,p,sizeof(op));
        unsigned len=F_LEN(&op);
        if (!len || len>r->act_ofs-w || op.arg1 || (op.len&F_OR))
            return -1;
        if (op.opcode==O_IN) {
            if ((seen&1) || len!=1 || !!(op.len&F_NOT)!=up)
                return -1;
            seen|=1;
        } else if (op.opcode==O_VIA) {
            ipfw_insn_if via;
            if ((seen&2) || (op.len&F_NOT) || len*4!=sizeof(via))
                return -1;
            memcpy(&via,p,sizeof(via));
            if (via.p.glob || !memchr(via.name,0,sizeof(via.name)) ||
                strcmp(via.name,want->name))
                return -1;
            seen|=2;
        } else if (op.opcode==O_NOP) {
            size_t n=strlen(want->comment)+1;
            if ((seen&4) || (op.len&F_NOT) || len!=1+(n+3)/4 ||
                memcmp(p+4,want->comment,n))
                return -1;
            seen|=4;
        } else
            return -1;
        w+=len;
    }
    return seen==7 ? 0 : -1;
}

static int
decode_into(const unsigned char *buf,size_t len,uint32_t *out,uint32_t capacity,
    uint32_t *count,const struct expected_rule *want,uint32_t rows[][WIDTH])
{
    unsigned verified=0;
    ipfw_cfg_lheader cfg;
    if (!buf || !out || !count || !capacity || capacity>ROWS ||
        len<sizeof(cfg) || len>LIMIT)
        return -1;
    memcpy(&cfg,buf,sizeof(cfg));
    if (cfg.opheader.opcode!=IP_FW_XGET || cfg.opheader.version!=IP_FW3_OPVER_1 ||
        cfg.flags!=IPFW_CFG_GET_STATIC || cfg.size!=len ||
        cfg.start_rule || cfg.end_rule)
        return -1;
    uint32_t used=0,last_rule=0;
    int have_rules=0,have_names=0;
    for (size_t off=sizeof(cfg);off<len;) {
        ipfw_obj_ctlv c;
        if (len-off<sizeof(c))
            return -1;
        memcpy(&c,buf+off,sizeof(c));
        if (c.head.length<sizeof(c) || c.head.length>len-off ||
            c.head.length%8 || !c.count || c.count>c.head.length/8)
            return -1;
        size_t pos=off+sizeof(c),end=off+c.head.length;
        if (c.head.type==IPFW_TLV_TBLNAME_LIST) {
            if (have_names || have_rules)
                return -1;
            have_names=1;
            for (uint32_t n=0;n<c.count;++n) {
                ipfw_obj_ntlv item;
                if (end-pos<sizeof(item))
                    return -1;
                memcpy(&item,buf+pos,sizeof(item));
                if (item.head.length!=sizeof(item) ||
                    !memchr(item.name,0,sizeof(item.name)) || item.set>=32)
                    return -1;
                pos+=sizeof(item);
            }
        } else if (c.head.type==IPFW_TLV_RULE_LIST) {
            if (have_rules)
                return -1;
            have_rules=1;
            for (uint32_t n=0;n<c.count;++n) {
                ipfw_obj_tlv t;
                struct ip_fw_rule r;
                const size_t base=offsetof(struct ip_fw_rule,cmd);
                if (end-pos<sizeof(t)+base)
                    return -1;
                memcpy(&t,buf+pos,sizeof(t));
                if (t.type!=IPFW_TLV_RULE_ENT || t.flags ||
                    t.length<sizeof(t)+base || t.length>end-pos || t.length%8)
                    return -1;
                memset(&r,0,sizeof(r));
                memcpy(&r,buf+pos+sizeof(t),base);
                size_t size=base+(size_t)r.cmd_len*4;
                if (!r.cmd_len || r.act_ofs>=r.cmd_len || r.set>=32 ||
                    r.rulenum<last_rule || r.rulenum>65535 ||
                    sizeof(t)+((size+7)&~(size_t)7)!=t.length)
                    return -1;
                last_rule=r.rulenum;
                int boundary=0,shaping=0;
                for (unsigned word=0;word<r.cmd_len;) {
                    ipfw_insn ins;
                    memcpy(&ins,buf+pos+sizeof(t)+base+4*word,sizeof(ins));
                    unsigned words=F_LEN(&ins);
                    if (!words || words>r.cmd_len-word || ins.opcode>=O_LAST_OPCODE)
                        return -1;
                    if (word==r.act_ofs)
                        boundary=1;
                    if (ins.opcode==O_QUEUE || ins.opcode==O_PIPE) {
                        /* Reject indirect tablearg and unknown modifier forms.
                         * Disabled numeric references are still inventoried. */
                        if (word<r.act_ofs || words!=1 ||
                            ins.len&(F_NOT|F_OR) || !ins.arg1 ||
                            ins.arg1==65535 || shaping++ || used>=capacity)
                            return -1;
                        /* A bypass via either selected pipe is a conflict
                         * even if its rule set is currently disabled. */
                        if (want && ins.opcode==O_PIPE &&
                            (ins.arg1==want[0].pipe || ins.arg1==want[1].pipe))
                            return -1;
                        if (want && ins.opcode==O_QUEUE) {
                            for (unsigned i=0;i<2;++i) {
                                if (ins.arg1!=want[i].queue)
                                    continue;
                                if ((verified&(1u<<i)) || word!=r.act_ofs ||
                                    !(cfg.set_mask&(1u<<r.set)) ||
                                    plain_queue(buf+pos+sizeof(t)+base,&r,&want[i],i))
                                    return -1;
                                verified|=1u<<i;
                            }
                        }
                        rows[used][0]=r.rulenum;
                        rows[used][1]=r.set;
                        rows[used][2]=(cfg.set_mask>>r.set)&1u;
                        rows[used][3]=ins.opcode==O_QUEUE?1u:2u;
                        rows[used][4]=ins.arg1;
                        ++used;
                    }
                    word+=words;
                }
                if (!boundary)
                    return -1;
                pos+=t.length;
            }
        } else
            return -1;
        if (pos!=end)
            return -1;
        off=end;
    }
    if (!have_rules || last_rule!=65535 || (want && verified!=3))
        return -1;
    memcpy(out,rows,used*WIDTH*sizeof(uint32_t));
    *count=used;
    return 0;
}

/* Keep the large diagnostic staging area off the selected-pair stack.
 * Both paths walk the complete inventory before publishing any output. */
static __attribute__((noinline)) int
decode_inventory(const unsigned char *buf,size_t len,uint32_t *out,uint32_t capacity,
    uint32_t *count,const struct expected_rule *want)
{
    uint32_t rows[ROWS][WIDTH];
    return decode_into(buf,len,out,capacity,count,want,rows);
}

static int
decode(const unsigned char *buf,size_t len,uint32_t *out,uint32_t capacity,
    uint32_t *count,const struct expected_rule *want)
{
    if (want && capacity==2) {
        uint32_t pair[2][WIDTH];
        return decode_into(buf,len,out,capacity,count,want,pair);
    }
    return decode_inventory(buf,len,out,capacity,count,want);
}

EXPORT uint32_t asqm_rule_abi(void) { return 2; }
#ifdef ASQM_RULE_FIXTURE
EXPORT int fixture_rules(const unsigned char *buf,size_t len,uint32_t *out,
    uint32_t capacity,uint32_t *count)
{
    return decode(buf,len,out,capacity,count,NULL);
}
EXPORT int fixture_selected(const unsigned char *buf,size_t len,uint32_t *out,
    uint32_t capacity,uint32_t *count,const struct expected_rule *want)
{
    return decode(buf,len,out,capacity,count,want);
}
#else
static int read_inventory(uint32_t *out,uint32_t capacity,uint32_t *count,const struct expected_rule *want,
    unsigned char *buf,size_t size)
{
    if (!out || !count || !capacity || capacity>ROWS || !buf || size!=LIMIT)
        return -1;
    ipfw_cfg_lheader req={0};
    req.opheader.opcode=IP_FW_XGET;
    req.opheader.version=IP_FW3_OPVER_1;
    req.flags=IPFW_CFG_GET_STATIC;
    req.size=LIMIT;
    memcpy(buf,&req,sizeof(req));
    int result=-1;
    socklen_t len=LIMIT;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd>=0) {
        if (getsockopt(fd,IPPROTO_IP,IP_FW3,buf,&len)==0 &&
            len<=LIMIT)
            result=decode(buf,len,out,capacity,count,want);
        close(fd);
    }
    /* Zero all possibly returned data before reusing the workspace.
     * Failure length is untrusted, including on partial kernel replies. */
    memset(buf,0,result==0 ? len : LIMIT);
    return result;
}
EXPORT int asqm_read_rules(uint32_t *out,uint32_t capacity,uint32_t *count,
    unsigned char *buf,size_t size)
{
    return read_inventory(out,capacity,count,NULL,buf,size);
}
EXPORT int asqm_read_selected_pair(uint32_t *out,uint32_t capacity,uint32_t *count,
    const struct expected_rule *want,unsigned char *buf,size_t size)
{
    if (!want || want[0].queue==want[1].queue || want[0].pipe==want[1].pipe)
        return -1;
    return read_inventory(out,capacity,count,want,buf,size);
}
#endif
