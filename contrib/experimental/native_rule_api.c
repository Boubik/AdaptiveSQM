/* Read-only IP_FW_XGET static shaping reference inventory.
 * Experimental: not rule semantic equivalence or write authorization.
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

static int
decode(const unsigned char *buf,size_t len,uint32_t *out,uint32_t capacity,
    uint32_t *count)
{
    ipfw_cfg_lheader cfg;
    if (!buf || !out || !count || !capacity || capacity>ROWS ||
        len<sizeof(cfg) || len>LIMIT)
        return -1;
    memcpy(&cfg,buf,sizeof(cfg));
    if (cfg.opheader.opcode!=IP_FW_XGET || cfg.opheader.version!=IP_FW3_OPVER_1 ||
        cfg.flags!=IPFW_CFG_GET_STATIC || cfg.size!=len ||
        cfg.start_rule || cfg.end_rule)
        return -1;
    uint32_t rows[ROWS][WIDTH];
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
    if (!have_rules || last_rule!=65535)
        return -1;
    memcpy(out,rows,used*WIDTH*sizeof(uint32_t));
    *count=used;
    return 0;
}

EXPORT uint32_t asqm_rule_abi(void) { return 1; }
#ifdef ASQM_RULE_FIXTURE
EXPORT int fixture_rules(const unsigned char *buf,size_t len,uint32_t *out,
    uint32_t capacity,uint32_t *count)
{
    return decode(buf,len,out,capacity,count);
}
#else
EXPORT int asqm_read_rules(uint32_t *out,uint32_t capacity,uint32_t *count)
{
    if (!out || !count || !capacity || capacity>ROWS)
        return -1;
    unsigned char *buf=calloc(1,LIMIT);
    if (!buf)
        return -1;
    ipfw_cfg_lheader req={0};
    req.opheader.opcode=IP_FW_XGET;
    req.opheader.version=IP_FW3_OPVER_1;
    req.flags=IPFW_CFG_GET_STATIC;
    req.size=LIMIT;
    memcpy(buf,&req,sizeof(req));
    int result=-1;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC,IPPROTO_RAW);
    if (fd>=0) {
        socklen_t len=LIMIT;
        if (getsockopt(fd,IPPROTO_IP,IP_FW3,buf,&len)==0 &&
            len<=LIMIT)
            result=decode(buf,len,out,capacity,count);
        close(fd);
    }
    free(buf);
    return result;
}
#endif
