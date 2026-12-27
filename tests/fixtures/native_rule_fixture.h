/* Synthetic IPFW ABI, never used for native builds. */
#include <stdint.h>
#define IP_FW_XGET 97
#define IP_FW3_OPVER_1 1
#define IPFW_CFG_GET_STATIC 1
#define IPFW_TLV_TBLNAME_LIST 2
#define IPFW_TLV_RULE_LIST 3
#define IPFW_TLV_RULE_ENT 7
#define O_QUEUE 50
#define O_PIPE 51
#define O_LAST_OPCODE 100
#define F_NOT 128
#define F_OR 64
#define F_LEN(cmd) ((cmd)->len&63)
typedef struct { uint16_t opcode,version,reserved[2]; } ip_fw3_opheader;
typedef struct { ip_fw3_opheader opheader; uint32_t set_mask,spare,flags,size,start_rule,end_rule; } ipfw_cfg_lheader;
typedef struct { uint16_t type,flags; uint32_t length; } ipfw_obj_tlv;
typedef struct { ipfw_obj_tlv head; uint32_t count; uint16_t objsize; uint8_t version,flags; } ipfw_obj_ctlv;
typedef struct { ipfw_obj_tlv head; uint32_t idx; uint8_t set,type; uint16_t spare; char name[64]; } ipfw_obj_ntlv;
typedef struct { uint8_t opcode,len; uint16_t arg1; } ipfw_insn;
struct ip_fw_rule { uint16_t act_ofs,cmd_len,spare; uint8_t set,flags; uint32_t rulenum,id; ipfw_insn cmd[1]; };

#define O_IN 15
#define O_VIA 19
#define O_NOP 0
typedef struct { ipfw_insn o; union { int glob; } p; char name[16]; } ipfw_insn_if;
