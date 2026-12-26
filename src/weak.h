/* Carriers too weak for the squelch, on the inputs of repeaters: a spectrum in steps of 9.8 Hz of each such channel every
   0.41 s. tools/weak.py looks for lines in it. Portable C89, no hardware access. */
#ifndef WEAK_H
#define WEAK_H
#include <stdint.h>
#include "kernels.h"
#define WK_BLK  640             /* complex samples in a block, MON_BLK */
#define WK_CH   8               /* channels at most */
#define WK_N    512             /* FFT, at 5 kS/s: 0.1 s */
#define WK_BINS 400             /* of it, from -1953 Hz */
#define WK_SUM  8               /* half-overlapping FFTs added up */
#define WK_RING 8               /* spectra kept for the PC to fetch: one of each channel */

typedef struct {
    uint32_t block;             /* the last one in it, as in mon_audio_t */
    uint32_t ch;                /* channel index */
    uint32_t lev[WK_BINS / 4];  /* bytes, lowest first: 8 e + f for a power of 2^e (1 + f / 8). A carrier of
                                   amplitude A in the middle of a step gives WK_SUM * 2048 * A * A */
} wk_spec_t;

extern wk_spec_t *const g_wk_ring;
extern uint32_t g_wk_count;             /* spectra written */
void wk_init(void);
void wk_block(int row, int ch, const int16_t *RESTRICT iq, uint32_t block);     /* row: 0 to WK_CH - 1 */
#endif
