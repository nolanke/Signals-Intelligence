/* How a transmitter comes on: I and Q of an FM channel from the block before its squelch opened. The carrier rises in
   that block or in the first 5 ms of the next, as the squelch wants a steady envelope for four fifths of a block. For
   tools/calls.py. Portable C89, no hardware access. */
#ifndef KEYUP_H
#define KEYUP_H
#include <stdint.h>
#include "kernels.h"
#define KU_BLK   640            /* complex samples in a block, MON_BLK: 25.6 ms */
#define KU_ROWS  44             /* channels, MON_VOICE */
#define KU_PARTS 6              /* blocks kept of each start, 0: the one before */
#define KU_RING  32             /* parts kept for the PC to fetch */

typedef struct {
    uint32_t block;             /* as in mon_audio_t */
    uint32_t what;              /* channel index + 256 * part + 65536 * shift */
    uint32_t iq[KU_BLK / 2];    /* bytes, I first, lowest byte first: byte * 2^shift is I or Q */
} ku_part_t;

extern ku_part_t *const g_ku_ring;
extern uint32_t g_ku_count;             /* parts written */
void ku_init(void);
/* Once a block for each channel. row: its place, 0 to KU_ROWS - 1; opened: its squelch opened in this block;
   shut: it is closed, keep the block in case it is the one before. */
void ku_block(int row, int ch, const int16_t *RESTRICT iq, uint32_t block, int opened, int shut);
#endif
