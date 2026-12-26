/* DCS, DTMF and 1750 Hz: see calls.h. */
#include <math.h>
#include "calls.h"
#include "kernels.h"

#define PI 3.14159265358979
#define NF 9
#define HOP (DT_N / 2)
#define STEP_HZ (25000.0f / 131072.0f)  /* of the audio */
#define PURE  0.65f                     /* share of the sound that must be in the tones */
#define LEAST 150.0f                    /* Hz of deviation of each tone */
#define LONG  12                        /* looks, 0.15 s, for the 1750 Hz tone */
#define BITS  23
#define GOLAY 0xC75u

static const uint16_t k_hz[NF] = { 697, 770, 852, 941, 1209, 1336, 1477, 1633, 1750 };
static const int8_t k_digit[4][4] = { { 1, 2, 3, 10 }, { 4, 5, 6, 11 }, { 7, 8, 9, 12 }, { 14, 0, 15, 13 } };
static int16_t c_cos[NF][DT_N], c_sin[NF][DT_N], c_win[DT_N];
static float c_gain[NF];                /* the difference of neighbours makes high tones stronger: power, undone */

void calls_setup(void)
{
    int i, k;
    for (i = 0; i < DT_N; i++) c_win[i] = (int16_t)floor(8192 * (1 - cos(2 * PI * (i + 0.5) / DT_N)) + 0.5);
    for (k = 0; k < NF; k++) {
        double w = 2 * PI * k_hz[k] / 12500.0;
        for (i = 0; i < DT_N; i++) {
            c_cos[k][i] = (int16_t)floor(c_win[i] * cos(w * i) + 0.5);
            c_sin[k][i] = (int16_t)floor(c_win[i] * sin(w * i) + 0.5);
        }
        c_gain[k] = (float)(1 / (sin(w / 2) * sin(w / 2)));     /* half the difference: sin(w / 2) */
    }
}

void dt_start(dt_rx_t *r)
{
    int i;
    r->last = r->told = -1;
    r->count = r->gone = 0;
    for (i = 0; i <= HOP; i++) r->old[i] = 0;
}

/* What is in DT_N samples: -1, a digit or DT_BURST. x: half the differences of neighbours. */
static int heard(const int16_t *RESTRICT x)
{
    float p[NF], all, amp;
    int i, k, a = 0, b = 4;
    int64_t e = 0;
#ifdef _TMS320C6X
    #pragma MUST_ITERATE(DT_N, DT_N)
#endif
    for (i = 0; i < DT_N; i++) e += (int64_t)(x[i] * x[i]) * c_win[i];
    if (e < 1) return -1;
    all = (float)e * DT_N;                              /* a tone alone has p[k] = all */
    for (k = 0; k < NF; k++) {
        const int16_t *RESTRICT c = c_cos[k], *RESTRICT s = c_sin[k];
        int32_t re = 0, im = 0;
#ifdef _TMS320C6X
        #pragma MUST_ITERATE(DT_N, DT_N)
#endif
        for (i = 0; i < DT_N; i++) { re += (x[i] * c[i]) >> 10; im += (x[i] * s[i]) >> 10; }
        /* a tone of A: re^2 + im^2 = (A / 2 * 8192 / 1024 * DT_N)^2, e = A^2 / 2 * 8192 * DT_N */
        p[k] = ((float)re * re + (float)im * im) * 256.0f;
        if (k < 4 && p[k] > p[a]) a = k;
        if (k > 4 && k < 8 && p[k] > p[b]) b = k;
    }
    amp = LEAST / STEP_HZ * 4 * DT_N;
    amp = amp * amp * 256.0f;
    if (p[8] > PURE * all) return p[8] * c_gain[8] > amp ? DT_BURST : -1;
    if (p[a] + p[b] < PURE * all || p[a] * c_gain[a] < amp || p[b] * c_gain[b] < amp) return -1;
    p[a] *= c_gain[a];                                  /* transmitters make high tones up to 5 dB louder */
    p[b] *= c_gain[b];
    if (p[b] > 16 * p[a] || p[a] > 8 * p[b]) return -1;
    return k_digit[a][b - 4];
}

int dt_take(dt_rx_t *r, const int16_t *pcm, int *out)
{
    static int16_t x[HOP + 1 + DT_N], d[HOP + DT_N];
    int i, h, k, n = 0;
    for (i = 0; i <= HOP; i++) x[i] = r->old[i];
    for (i = 0; i < DT_N; i++) x[HOP + 1 + i] = pcm[i];
    for (i = 0; i <= HOP; i++) r->old[i] = x[DT_N + i];
    for (i = 0; i < HOP + DT_N; i++) d[i] = (int16_t)((x[i + 1] - x[i]) >> 1);
    for (h = 0; h < 2; h++) {
        k = heard(d + h * HOP);
        r->count = k == r->last ? r->count + 1 : 1;
        r->last = k;
        if (k != r->told && ++r->gone >= 2) r->told = -1;
        if (k == r->told) r->gone = 0;
        if (k >= 0 && k != r->told && r->count >= (k == DT_BURST ? LONG : 2)) {
            r->told = k;
            r->gone = 0;
            out[n++] = k;
        }
    }
    return n;
}

/* The nine bits of the code if a turn of the 23 bits is a right word, the least one, or -1. First bit sent: bit 0. */
static int code_of(uint32_t w)
{
    int i, j, best = -1;
    for (i = 0; i < BITS; i++) {
        if ((w >> 9 & 7u) == 4u) {
            uint32_t r = (w & 0xFFFu) << 11;
            for (j = 22; j > 10; j--) if (r >> j & 1u) r ^= GOLAY << (j - 11);
            if (r == w >> 12 && (best < 0 || (int)(w & 511u) < best)) best = (int)(w & 511u);
        }
        w = w >> 1 | (w & 1u) << (BITS - 1);
    }
    return best;
}

int dcs_look(const int16_t *x, uint32_t *dev)
{
    static int32_t sum[DC_N + 1];
    const float len = 1250.0f / 134.4f;
    float top = 0;
    int i, k, n, start, code = -1;
    for (sum[0] = 0, i = 0; i < DC_N; i++) sum[i + 1] = sum[i] + x[i];
    for (start = 0; start < 10; start++) {              /* where a bit begins */
        float bit[DC_N / 9 + 1], fold[BITS], lo, hi, mid, a = 0, b = 0, off = 0;
        int na = 0, nb = 0;
        uint32_t w = 0;
        for (i = 0; i < BITS; i++) fold[i] = 0;
        for (n = 0; ; n++) {                            /* the middle of each bit, 7 samples */
            i = start + (int)(n * len + 1.2f);
            if (i + 7 > DC_N) break;
            bit[n] = (float)(sum[i + 7] - sum[i]) / 7;
        }
        n -= n % BITS;                                  /* 5 whole words */
        for (i = 0; i < n; i++) fold[i % BITS] += bit[i] * BITS / n;
        for (lo = hi = fold[0], i = 1; i < BITS; i++) { if (fold[i] < lo) lo = fold[i]; if (fold[i] > hi) hi = fold[i]; }
        mid = (lo + hi) / 2;
        for (i = 0; i < BITS; i++) if (fold[i] > mid) { w |= 1u << i; a += fold[i]; na++; } else { b += fold[i]; nb++; }
        if (!na || !nb) continue;
        a /= na;
        b /= nb;
        for (i = 0; i < n; i++) { float v = bit[i] - (w >> (i % BITS) & 1u ? a : b); off += v * v / n; }
        lo = (a - b) / 2;
        if (lo * STEP_HZ < 100 || off > 0.16f * lo * lo || lo * lo / (off + 1) < top) continue;
        k = code_of(w);
        if (k < 0) continue;
        top = lo * lo / (off + 1);
        code = k;
        *dev = (uint32_t)(lo * STEP_HZ + 0.5f);
    }
    return code;
}
