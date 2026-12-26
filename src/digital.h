/* Which digital voice is on an FM channel: DMR, C4FM (Yaesu System Fusion) or D-STAR, by their sync
   patterns. Only the mode, not who speaks. Portable C89, no hardware access. */
#ifndef DIGITAL_H
#define DIGITAL_H
#include <stdint.h>
#define DV_N   63                       /* samples at 12.5 kS/s of the longest pattern, 24 symbols at 4800 a second */
#define DV_BLK 320
enum { DV_NONE, DV_DMR_REPEATER, DV_DMR_DIRECT, DV_C4FM, DV_DSTAR };
typedef struct {
    int32_t time, told;                 /* samples since the start; modes reported, one bit each */
    int32_t hit[5];                     /* when a pattern of the mode was last seen, or -1 */
    int16_t old[DV_N - 1];
} dv_rx_t;

void dv_setup(void);
void dv_start(dv_rx_t *r);              /* a new transmission */
/* The next DV_BLK samples of FM audio, not de-emphasised, 25000 / 131072 Hz a step. Returns the mode when it
   is sure of a new one: the pattern twice, a whole number of frames apart. dev: Hz of deviation, r.m.s. */
int dv_take(dv_rx_t *r, const int16_t *pcm, uint32_t *dev);
#endif
