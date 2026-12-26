/* Digital voice on FM channels: see digital.h. The patterns are from ETSI TS 102 361-1 (DMR) and, as those of
   the others, from MMDVMHost (GPL v2 or later) by Jonathan Naylor, G4KLX. */
#include <math.h>
#include "digital.h"
#include "kernels.h"

#define PI 3.14159265358979
#define PATTERNS 6
#define NEED 0.80                       /* likeness that counts, 1 at best */
#define FLOOR 40                        /* least deviation, r.m.s., in steps of 8 * 0.19 Hz: 60 Hz */
#define FAR  (12500 * 2)                /* patterns this far apart no longer count as a pair */

/* Symbols of 2 bits, the first on top: 01 is 3, 00 1, 10 -1, 11 -3. The data patterns of DMR are the voice ones
   upside down, so either sign counts. D-STAR has 1 bit for each symbol, here 01 and 11. */
static const struct { uint32_t hi, lo; int n, mode; } k_sync[PATTERNS] = {
    { 0x755Fu, 0xD7DF75F7u, 24, DV_DMR_REPEATER },
    { 0x7F7Du, 0x5DD57DFDu, 24, DV_DMR_DIRECT },
    { 0x5D57u, 0x7F7757FFu, 24, DV_DMR_DIRECT },        /* direct, slot 1 and slot 2 */
    { 0x7DFFu, 0xD5F55D5Fu, 24, DV_DMR_DIRECT },
    { 0x7777u, 0x75DFD77Fu, 24, DV_DSTAR },             /* 101010101011010001101000 */
    { 0xD4u, 0x71C9634Du, 20, DV_C4FM }                 /* another length: last, see energy() */
};
/* Samples between two patterns: a multiple of these (30, 100 and 420 ms) */
static const int32_t k_every[5] = { 1, 375, 375, 1250, 5250 };
static int16_t d_ref[PATTERNS][DV_N + 1];
static int32_t d_need[PATTERNS];        /* NEED^2 times the pattern's own energy, / 2^10 */
static int d_len[PATTERNS];

/* A pulse of the root raised cosine filter in the transmitter, roll-off 0.2; t in symbols. */
static double pulse(double t)
{
    const double b = 0.2;
    double x = 4 * b * t;
    if (fabs(t) < 1e-6) return 1 - b + 4 * b / PI;
    if (fabs(fabs(x) - 1) < 1e-6) return b / sqrt(2.0) * ((1 + 2 / PI) * sin(PI / 4 / b) + (1 - 2 / PI) * cos(PI / 4 / b));
    return (sin(PI * t * (1 - b)) + x * cos(PI * t * (1 + b))) / (PI * t * (1 - x * x));
}

void dv_setup(void)
{
    static const int k_level[4] = { 1, 3, -1, -3 };
    double v[DV_N + 1], mean, e;
    int p, i, k;
    for (p = 0; p < PATTERNS; p++) {
        int n = d_len[p] = (int)(k_sync[p].n * 12500 / 4800);
        for (mean = 0, i = 0; i < n; i++) {
            double t = (i + 0.5) * 4800 / 12500.0 - 0.5;
            for (v[i] = 0, k = 0; k < k_sync[p].n; k++) {
                int s = 2 * (k_sync[p].n - 1 - k);
                v[i] += k_level[(s >= 32 ? k_sync[p].hi >> (s - 32) : k_sync[p].lo >> s) & 3] * pulse(t - k);
            }
            mean += v[i] / n;
        }
        for (e = 0, i = 0; i < n; i++) {
            d_ref[p][i] = (int16_t)floor((v[i] - mean) * 120 + 0.5);
            e += (double)d_ref[p][i] * d_ref[p][i];
        }
        d_need[p] = (int32_t)(NEED * NEED * e / 1024);
    }
}

void dv_start(dv_rx_t *r)
{
    int i;
    r->time = r->told = 0;
    for (i = 0; i < 5; i++) r->hit[i] = -1;
    for (i = 0; i < DV_N - 1; i++) r->old[i] = 0;
}

/* Half the energy of the n samples from each place on, without their mean. */
static void energy(const int16_t *RESTRICT x, int n, int32_t *RESTRICT e)
{
    const int32_t part = 65536 / n;                     /* a division for each sample would take most of the time */
    int32_t sum = 0;
    uint32_t all = 0;
    int i;
    for (i = 0; i < n - 1; i++) { sum += x[i]; all += (uint32_t)(x[i] * x[i]); }
    for (i = 0; i < DV_BLK; i++) {
        int32_t in = x[i + n - 1], out = x[i], q;
        sum += in;
        all += (uint32_t)(in * in);
        q = (int32_t)((int64_t)sum * sum >> 10);
        e[i] = (int32_t)((all - (uint32_t)((int64_t)q * part >> 6)) >> 1);
        sum -= out;
        all -= (uint32_t)(out * out);
    }
}

int dv_take(dv_rx_t *r, const int16_t *pcm, uint32_t *dev)
{
    static int16_t x[DV_N - 1 + DV_BLK];
    static int32_t c[DV_BLK], e[DV_BLK];
    int p, i, k, found = DV_NONE;
    for (i = 0; i < DV_N - 1; i++) x[i] = r->old[i];
    for (i = 0; i < DV_BLK; i++) x[DV_N - 1 + i] = (int16_t)(pcm[i] >> 3);
    for (p = 0; p < PATTERNS; p++) {
        const int16_t *RESTRICT f = d_ref[p];
        const int m = k_sync[p].mode, n = d_len[p];
        const int32_t least = FLOOR * FLOOR * n / 2, need = d_need[p];
        if (!p || n != d_len[p - 1]) energy(x, n, e);
        if (r->told >> m & 1) continue;
        for (i = 0; i < DV_BLK; i++) {
            const int16_t *RESTRICT q = x + i;
            int32_t a = 0;
#ifdef _TMS320C6X
            #pragma MUST_ITERATE(52, 62, 2)
#endif
            for (k = 0; k < n; k++) a += q[k] * f[k];
            c[i] = a;
        }
        for (i = 0; i < DV_BLK; i++) {
            int32_t gap, off;
            if (e[i] < least || (int64_t)c[i] * c[i] >> 11 < (int64_t)e[i] * need) continue;
            gap = r->time + i - r->hit[m];
            if (r->hit[m] >= 0 && gap < 4) continue;    /* the same one */
            off = (gap + 2) % k_every[m];
            if (r->hit[m] >= 0 && gap < FAR && gap > 300 && off <= 4) {
                r->told |= 1 << m;
                *dev = (uint32_t)(sqrt(2.0 * e[i] / n) * (8 * 25000 / 131072.0) + 0.5);
                found = m;
                break;
            }
            r->hit[m] = r->time + i;
        }
    }
    r->time += DV_BLK;
    for (i = 0; i < DV_N - 1; i++) r->old[i] = x[DV_BLK + i];
    return found;
}
