/* Synthetic queue ABI for offline tests only. */
#include <stdint.h>
#define DN_MAX_ID 65536u
#define DN_CMD_GET 130
#define DN_FS 2
#define DN_FLOW 8
#define DN_QSIZE_BYTES 8u
#define DN_NOERROR 2u
#define DN_QHT_HASH 4u
struct dn_id { uint16_t len; uint8_t type,subtype; uint32_t id; };
struct dn_fs { struct dn_id oid; uint32_t fs_nr,sched_nr,flags,buckets; int32_t qsize,par[4],plr[4]; };
struct dn_flow { struct dn_id oid; uint64_t packets; };
