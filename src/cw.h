/* CW (Morse) decoder from audio. Portable C89, no hardware access.
     cw_tone    tone level per block of CW_N samples: quadrature mix, I/Q
                summed over the last 3 blocks (12 ms), then the magnitude
     cw_decode  key up/down with adaptive levels, element timing, Morse table
     cw_spectrum_add, cw_peak  find the tone first (FFT over the first 4 s)
   Speed is learnt from the signal: no WPM setting. */
#ifndef CW_H
#define CW_H
#include <stdint.h>
#include "kernels.h"            /* RESTRICT */

#define CW_N      48            /* samples per block: 4 ms at 12 kHz */
#define CW_FFT    1024          /* tone search FFT */
#define CW_FFT_LOG2 10
#define CW_QUEUE  64            /* marks kept for learning dot/dash lengths */
#define CW_HIST   1024          /* levels kept until then: 4 s, replayed after */

typedef struct {
    uint32_t ph, step;          /* tone oscillator */
    int32_t ci[3], cq[3];       /* last blocks' I/Q, summed before the magnitude */
    int cidx, started, on, locked, nq;
    int32_t lo, hi;             /* noise and signal level */
    int32_t dur, pend, gap;     /* blocks: current state, mark held back, gap before it */
    int32_t sh, lg;             /* mean dot and dash length, blocks x 16 */
    int32_t peak, ppeak;        /* highest level in the current / held mark */
    int32_t qm[CW_QUEUE], qp[CW_QUEUE];
    int32_t hist[CW_HIST];
    int nhist;
    uint32_t code;              /* 1 then one bit per element, dash = 1 */
    char *out;
    uint32_t nout, maxout;
} cw_t;

/* tone_step = tone Hz * 2^32 / sample rate */
void cw_init(cw_t *s, uint32_t tone_step, char *out, uint32_t maxout);
/* nblk blocks of CW_N samples in, nblk levels out */
void cw_tone(cw_t *s, const int16_t *RESTRICT x, int32_t *RESTRICT lvl, int nblk);
void cw_decode(cw_t *s, const int32_t *lvl, int nblk);
void cw_finish(cw_t *s);        /* end of input; out is then 0-terminated */
/* Tone search, before decoding. x: CW_FFT samples; work: 2 * CW_FFT;
   acc: CW_FFT / 2 sums, zeroed by the caller. */
void cw_spectrum_add(const int16_t *x, int16_t *work, int32_t *acc);
uint32_t cw_peak(const int32_t *acc, uint32_t rate, uint32_t lo_hz, uint32_t hi_hz);
#endif
