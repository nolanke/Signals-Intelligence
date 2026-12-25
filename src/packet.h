/* 1200 baud packet (APRS) from up to PK_CH channels of monitor.c, decoded on another
   core. Core 0 calls pk_send(); core 1 calls pk_poll() for ever. The cores only
   write into each other's memory: see share.h. */
#ifndef PACKET_H
#define PACKET_H
#include <stdint.h>
#include "aprs.h"
#define PK_BLK    640           /* complex samples at 25 kS/s: 25.6 ms, MON_BLK */
#define PK_IN     8             /* blocks on the way */
#define PK_OUT    32            /* decoded packets kept for the PC */
#define PK_CH     3             /* channels: 144.800, 145.825 for the ISS, 144.950 */
#define PK_WIDE   1             /* the one that Doppler moves, so not to be filtered closer */
#define PK_RX     3             /* receivers with different tone balance */
#define PK_WORDS  84            /* room for 336 bytes */

typedef struct { uint32_t seq, ch, iq[PK_BLK], sum; } pk_block_t;
typedef struct { uint32_t seq, block, len, rx, data[PK_WORDS], sum; } pk_frame_t;   /* rx: + 256 * channel */
typedef struct { uint32_t blocks, lost, crc_errors, busy, frames, sum; } pk_stat_t;

extern pk_frame_t g_pk_out[PK_OUT];     /* on core 0; packet n is in n % PK_OUT, seq n + 1 */
extern pk_stat_t g_pk_stat;             /* on core 0 */
void pk_init(void);                     /* on both cores, before the first block */
void pk_send(const int16_t *iq, int ch);        /* core 0: PK_BLK samples, I and Q */
int pk_poll(void);                      /* core 1: 1 if there was a block to decode */
#endif
