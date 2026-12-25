/* AFSK1200 / AX.25 receiver from complex baseband samples. Portable C89, no
   hardware access. Stages, called per block:
     aprs_fir_decim  low-pass 48 taps, keep every 3rd sample  (I/Q in, I/Q out)
     aprs_fm_disc    phase change per sample                    (I/Q in, audio out)
     aprs_afsk       1200/2200 Hz tone correlators              (audio in, soft bits out)
     aprs_bits       clock recovery, NRZI, HDLC, CRC            (soft bits in, frames out) */
#ifndef APRS_H
#define APRS_H
#include <stdint.h>
#include "kernels.h"            /* RESTRICT */

#define APRS_TAPS     48
#define APRS_DECIM    3
#define APRS_WIN      11        /* correlator window, about 1 bit at 13021 Hz */
#define APRS_RING     13        /* the longest window */
#define APRS_MAXLEN   332       /* AX.25 frame, with FCS */
#define APRS_MAXFRAMES 64

typedef struct {
    uint32_t at;                /* audio sample index of the closing flag */
    uint32_t len;               /* bytes, without the FCS */
    uint8_t data[APRS_MAXLEN];
} aprs_frame_t;

typedef struct {
    /* audio rate: phase per sample of 1200 Hz, 2200 Hz and the bit clock; samples
       per bit; > 0 weakens the 2200 Hz tone, < 0 the 1200 Hz tone, 3 dB each */
    uint32_t step_m, step_s, step_b;
    int win, twist;
    /* FM discriminator */
    int32_t pi, pq;
    /* tone correlators */
    uint32_t ph_m, ph_s;
    int32_t ring[APRS_RING][4];
    int32_t sum[4];
    int widx;
    /* clock recovery and HDLC */
    int32_t pll;
    int last_soft, last_bit, ones;
    uint32_t nbits;
    uint8_t cur;
    uint8_t buf[APRS_MAXLEN];
    uint32_t audio_index;
    uint32_t nframes, crc_errors;
    aprs_frame_t *frames;
} aprs_t;

void aprs_init(aprs_t *s, aprs_frame_t *frames);        /* audio at 13021 S/s */
void aprs_rate_12500(aprs_t *s);        /* after aprs_init(): audio at 12500 S/s */
/* x: (APRS_TAPS - 1 + n) complex samples, interleaved I, Q; n a multiple of 3.
   y: n / 3 complex samples. Output = sum(x * h) >> (15 - gain). */
void aprs_fir_decim(const int16_t *RESTRICT x, int16_t *RESTRICT y, int n, int gain);
/* n complex samples in, n audio samples out: 65536 = one turn per sample. */
void aprs_fm_disc(aprs_t *s, const int16_t *RESTRICT x, int16_t *RESTRICT a, int n);
/* n audio samples in, n soft decisions out: > 0 means mark (1200 Hz). */
void aprs_afsk(aprs_t *s, const int16_t *RESTRICT a, int32_t *RESTRICT d, int n);
void aprs_bits(aprs_t *s, const int32_t *d, int n);
int32_t aprs_atan2(int32_t y, int32_t x);   /* 65536 = one turn */
uint32_t aprs_crc16(const uint8_t *p, uint32_t n);
#endif
