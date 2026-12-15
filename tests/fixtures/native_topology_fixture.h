/* Synthetic ABI only; real build uses FreeBSD headers. */
#include <stdint.h>
#define DN_MAX_ID 65536
enum { DN_LINK=1,DN_FS,DN_SCH,DN_SCH_I,DN_QUEUE,DN_DELAY_LINE,DN_PROFILE,DN_FLOW,DN_TEXT,DN_CMD_GET=130 };
struct dn_id { uint16_t len; uint8_t type,subtype; uint32_t id; };
struct dn_link { struct dn_id oid; int32_t link_nr; uint32_t bandwidth; int delay; uint64_t burst; };
#define DN_QSIZE_BYTES 8u
#define DN_NOERROR 2u
#define DN_QHT_HASH 4u
struct dn_fs { struct dn_id oid; uint32_t fs_nr,sched_nr,flags,buckets; int32_t qsize,par[4],plr[4]; };
struct dn_sch { struct dn_id oid; uint32_t sched_nr,buckets,flags; char name[16]; };
struct dn_flow { struct dn_id oid; uint64_t packets; };
