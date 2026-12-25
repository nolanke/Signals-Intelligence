/* See ddc.h. */
#include "ddc.h"
#define HIST (2 * (DDC_TAPS - DDC_DECIM))

void ddc_init(ddc_t *s)
{
    int i;
    for (i = 0; i < HIST; i++) s->x[i] = 0;
}

int ddc_run(ddc_t *s, const uint8_t *RESTRICT u, int n, int16_t *RESTRICT y)
{
    int16_t *RESTRICT d = s->x + HIST;
    int k, j;
    /* 2 * byte - 255 is the sample without offset. Times 1, -j, -1, j. */
    for (k = 0; k < n; k += 4) {
        const uint8_t *p = u + 2 * k;
        int16_t *q = d + 2 * k;
        q[0] = (int16_t)(2 * p[0] - 255);  q[1] = (int16_t)(2 * p[1] - 255);
        q[2] = (int16_t)(2 * p[3] - 255);  q[3] = (int16_t)(255 - 2 * p[2]);
        q[4] = (int16_t)(255 - 2 * p[4]);  q[5] = (int16_t)(255 - 2 * p[5]);
        q[6] = (int16_t)(255 - 2 * p[7]);  q[7] = (int16_t)(2 * p[6] - 255);
    }
    for (k = 0; k < n / DDC_DECIM; k++) {
        const int16_t *p = s->x + 2 * DDC_DECIM * k;
        int32_t ai = 256, aq = 256;
        for (j = 0; j < DDC_TAPS; j++) {
            ai += p[2 * j] * k_ddc[j];
            aq += p[2 * j + 1] * k_ddc[j];
        }
        y[2 * k] = (int16_t)(ai >> 9);                  /* full scale is 16384 */
        y[2 * k + 1] = (int16_t)(aq >> 9);
    }
    for (k = 0; k < HIST; k++) s->x[k] = s->x[2 * n + k];
    return n / DDC_DECIM;
}
