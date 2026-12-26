/* See weak.h. */
#include "weak.h"
#include "weak_tables.h"
#define OLD  (WK_TAPS - 5)              /* complex samples the filter needs of the block before */
#define HALF (WK_BLK / 5)               /* samples at 5 kS/s in a block; two of these are half an FFT */

/* 42 KB in the shared RAM, in two places: link/c6472.cmd. Only core 0 uses them. */
#ifdef _TMS320C6X
#pragma DATA_SECTION(w_old, ".shared")
#pragma DATA_SECTION(w_x, ".shared")
#pragma DATA_SECTION(w_f, ".shared")
#pragma DATA_SECTION(w_sum, ".shared")
#pragma DATA_SECTION(w_z, ".shared2")
#pragma DATA_SECTION(w_ring, ".shared2")
#endif
static int16_t w_old[WK_CH][2 * OLD], w_x[2 * (OLD + WK_BLK)];
static int16_t w_z[WK_CH][2 * WK_N];            /* the last 0.1 s at 5 kS/s; w_at: where the next sample goes */
static int32_t w_f[2 * WK_N];
static uint32_t w_sum[WK_CH][WK_BINS];
static wk_spec_t w_ring[WK_RING];
static int w_at[WK_CH], w_n[WK_CH];             /* w_n: FFTs added up, below 0: not full yet */
wk_spec_t *const g_wk_ring = w_ring;
uint32_t g_wk_count;

void wk_init(void)
{
    int c, k;
    for (c = 0; c < WK_CH; c++) {
        for (k = 0; k < 2 * OLD; k++) w_old[c][k] = 0;
        for (k = 0; k < WK_BINS; k++) w_sum[c][k] = 0;
        w_at[c] = 0;
        w_n[c] = -1;
    }
    g_wk_count = 0;
}

#define MUL(a, b) ((int32_t)(((int64_t)(a) * (b) + 16384) >> 15))

/* Radix 2, in place, input in bit-reversed order. |x| < 2^19 at first, so it stays inside 32 bits. */
static void fft(int32_t *RESTRICT x)
{
    int m, j, k;
    for (m = 1; m < WK_N; m *= 2) {
        for (j = 0; j < m; j++) {
            int32_t c = k_wk_cos[j * (WK_N / 2 / m)], s = k_wk_cos[(j * (WK_N / 2 / m) + WK_N / 4) & (WK_N - 1)];     /* cos, -sin */
            for (k = j; k < WK_N; k += 2 * m) {
                int32_t *a = x + 2 * k, *b = a + 2 * m;
                int32_t r = MUL(b[0], c) - MUL(b[1], s), i = MUL(b[0], s) + MUL(b[1], c);
                b[0] = a[0] - r; b[1] = a[1] - i;
                a[0] += r; a[1] += i;
            }
        }
    }
}

static void send(int row, int ch, uint32_t block)
{
    wk_spec_t *p = &w_ring[g_wk_count++ % WK_RING];
    int k, e;
    p->block = block;
    p->ch = (uint32_t)ch;
    for (k = 0; k < WK_BINS / 4; k++) p->lev[k] = 0;
    for (k = 0; k < WK_BINS; k++) {
        uint32_t v = w_sum[row][k];
        w_sum[row][k] = 0;
        if (v < 8) continue;
        for (e = 31; !(v >> e); e--) { }
        p->lev[k / 4] |= (8u * (uint32_t)e + (v >> (e - 3) & 7u)) << (8 * (k & 3));
    }
}

void wk_block(int row, int ch, const int16_t *RESTRICT iq, uint32_t block)
{
    int16_t *RESTRICT z = w_z[row];
    int k, j, at = w_at[row];
    for (k = 0; k < 2 * OLD; k++) w_x[k] = w_old[row][k];
    for (k = 0; k < 2 * WK_BLK; k++) w_x[2 * OLD + k] = iq[k];
    for (k = 0; k < 2 * OLD; k++) w_old[row][k] = w_x[2 * WK_BLK + k];
    for (k = 0; k < HALF; k++) {                /* low-pass 2.5 kHz and every fifth sample */
        const int16_t *x = w_x + 10 * k;
        int32_t r = 1 << 14, i = 1 << 14;
        for (j = 0; j < WK_TAPS; j++) { r += x[2 * j] * k_wk_low[j]; i += x[2 * j + 1] * k_wk_low[j]; }
        z[2 * (at + k)] = (int16_t)(r >> 15);
        z[2 * (at + k) + 1] = (int16_t)(i >> 15);
    }
    w_at[row] = at = (at + HALF) & (WK_N - 1);
    if (((at / HALF) & 1) != (row & 1)) return;         /* every other block, half of the channels each time */
    if (w_n[row] < 0) { if (at < 2 * HALF) w_n[row] = 0; return; }
    for (k = 0; k < WK_N; k++) {
        int n = (at + k) & (WK_N - 1), b = 0;
        int32_t w = (32768 - k_wk_cos[k]) >> 1;                 /* Hann */
        for (j = 0; j < 9; j++) b |= (k >> j & 1) << (8 - j);
        w_f[2 * b] = (z[2 * n] * w) >> 11;                      /* 16 times I and Q */
        w_f[2 * b + 1] = (z[2 * n + 1] * w) >> 11;
    }
    fft(w_f);
    for (k = 0; k < WK_BINS; k++) {
        const int32_t *f = w_f + 2 * ((k - WK_BINS / 2) & (WK_N - 1));
        uint64_t p = ((uint64_t)((int64_t)f[0] * f[0]) + (uint64_t)((int64_t)f[1] * f[1])) >> 13;
        p += w_sum[row][k];
        w_sum[row][k] = p > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)p;
    }
    if (++w_n[row] == WK_SUM) { w_n[row] = 0; send(row, ch, block); }
}
