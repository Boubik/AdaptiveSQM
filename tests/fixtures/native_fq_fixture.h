/* Synthetic offline ABI only. */
#include <stdint.h>
#define DN_MAX_ID 65536u
#define DN_API_VERSION 12500000u
#define DN_CMD_GET 130
#define DN_SCH_PARAMS 139
struct dn_id { uint16_t len; uint8_t type,subtype; uint32_t id; };
struct dn_extra_parms { struct dn_id oid; char name[16]; uint32_t nr; int64_t par[10]; };
