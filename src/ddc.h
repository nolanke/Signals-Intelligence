/* Down-converter for RTL-SDR samples: 8-bit I/Q at 1.25 MS/s, wanted signal at
   +312.5 kHz (a quarter of the rate, clear of the dongle's DC spike), to 16-bit
   I/Q at 39062.5 S/s centred on 0 Hz. */
#ifndef DDC_H
#define DDC_H
#include <stdint.h>
#include "kernels.h"
#include "ddc_tables.h"
#define DDC_MAX 704             /* complex samples per call, at most */

typedef struct { int16_t x[2 * (DDC_TAPS - DDC_DECIM + DDC_MAX)]; } ddc_t;
void ddc_init(ddc_t *s);
/* n: a multiple of DDC_DECIM. Returns n / DDC_DECIM complex samples in y. */
int ddc_run(ddc_t *s, const uint8_t *RESTRICT u, int n, int16_t *RESTRICT y);
#endif
