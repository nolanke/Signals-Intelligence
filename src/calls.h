/* Signals for other radios on the FM channels: DCS codes, DTMF digits and the 1750 Hz tone that opens
   repeaters. Portable C89, no hardware access. */
#ifndef CALLS_H
#define CALLS_H
#include <stdint.h>
#define DT_N   320                      /* samples at 12.5 kS/s looked at together, 25.6 ms; every half of that */
#define DT_BURST 16                     /* what dt_take() finds: 0 to 15 for 0123456789ABCD*#, or this */
typedef struct {
    int last, count, told;              /* found the time before, how often in a row, reported until it stops */
    int gone;                           /* looks without it */
    int16_t old[DT_N / 2 + 1];
} dt_rx_t;

void calls_setup(void);
void dt_start(dt_rx_t *r);              /* a new transmission */
/* The next DT_N samples of FM audio, not de-emphasised. out: what was found, at most 2. Returns how many. */
int dt_take(dt_rx_t *r, const int16_t *pcm, int *out);
/* The DCS code in 1.024 s of audio at 1250 S/s (tone.c): 0 to 511, or -1. Higher frequency is a 1. The same signal can
   be read as several codes, radiolog.py knows the usual one. dev: Hz. */
#define DC_N 1280
int dcs_look(const int16_t *x, uint32_t *dev);
#endif
