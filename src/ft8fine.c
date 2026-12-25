/* FT8 decoding with the phase of the tones, for core 2. The library's way (ft8_lib) takes only
   the strength of each tone. FT8 keeps its phase from symbol to symbol, so two or three symbols
   can be added up before the strength is taken; that is what WSJT-X does (ft8b.f90 describes the
   steps; this is written anew). About 2 dB more sensitive.

   One candidate: move it to 0 Hz and down to 156.25 S/s, 25 samples to a symbol; find time and
   frequency closer with the three sync groups; 8 tones of 79 symbols; how likely each of the 174
   bits is, from 1, 2 and 3 symbols together; error correction. Integers only, C99. */
#include "ft8fine.h"
#include "ft8_tables.h"
#include "ft8/constants.h"
#include "ft8/crc.h"

#define DOWN  20
#define SPS   25                        /* samples to a symbol after that */
#define EDGE  16                        /* samples to try before and after */
#define LEN   (FT8_NN * SPS + 2 * EDGE)
#define ROUNDS 30
#define HOLD(v, m) ((v) > (m) ? (m) : (v) < -(m) ? -(m) : (v))

typedef struct { int32_t i, q; } cx_t;
static cx_t s_x[LEN];
static cx_t s_c[FT8_NN][8];
static int s_start, s_freq;             /* of the message decoded last: sample; 1/128 of 3.125 Hz */

static uint32_t size(cx_t v)            /* sqrt(i^2 + q^2), 4% at most too large or small */
{
    uint32_t a = (uint32_t)(v.i < 0 ? -v.i : v.i), b = (uint32_t)(v.q < 0 ? -v.q : v.q), t;
    if (a < b) { t = a; a = b; b = t; }
    t = a - (a >> 3) + (b >> 1);
    return a > t ? a : t;
}

/* The candidate alone: its 8 tones around 0 Hz. */
static void take(const int16_t *x, int start, int bin)
{
    static int32_t ii[FF_TAPS], qq[FF_TAPS];            /* the last ones, moved to 0 Hz */
    int from = start - EDGE * DOWN - FF_TAPS / 2 + DOWN / 2, i, j, k, w;
    int step = ((bin + 7) % FT_N + FT_N) % FT_N;
    int32_t top = 0;
    w = (int)(((int64_t)step * ((from % FT_N + FT_N) % FT_N)) % FT_N);
    for (i = 1 - FF_TAPS / DOWN; i < LEN; i++) {
        int at = from + (i + FF_TAPS / DOWN - 1) * DOWN;
        int32_t r = 1 << 14, q = 1 << 14;
        for (k = 0; k < FF_TAPS - DOWN; k++) { ii[k] = ii[k + DOWN]; qq[k] = qq[k + DOWN]; }
        for (j = 0; j < DOWN; j++, k++, at++) {
            int32_t c = k_ft_w[2 * w], s = k_ft_w[2 * w + 1], u = 0, v = 0;
            if (at >= 0 && at < FF_LEN) { u = x[2 * at]; v = x[2 * at + 1]; }
            ii[k] = (u * c + v * s) >> 13;              /* times 4 */
            qq[k] = (v * c - u * s) >> 13;
            w += step;
            if (w >= FT_N) w -= FT_N;
        }
        if (i < 0) continue;
        for (k = 0; k < FF_TAPS; k++) {
            r += (ii[k] >> 2) * k_ff_fir[k] + (((ii[k] & 3) * k_ff_fir[k]) >> 2);
            q += (qq[k] >> 2) * k_ff_fir[k] + (((qq[k] & 3) * k_ff_fir[k]) >> 2);
        }
        s_x[i].i = r >> 11;                             /* times 16 */
        s_x[i].q = q >> 11;
        top |= s_x[i].i < 0 ? -s_x[i].i : s_x[i].i;
        top |= s_x[i].q < 0 ? -s_x[i].q : s_x[i].q;
    }
    for (k = 0; top >> k > 16383; k++) { }
    for (i = 0; i < LEN; i++) { s_x[i].i >>= k; s_x[i].q >>= k; }
}

/* One tone of one symbol. fine: 1/64 of a tone step added to the frequency. Tones are at odd
   multiples of 3.125 Hz here, half a turn too much or too little in each symbol: put right. */
static cx_t tone(int at, int sym, int which, int fine)
{
    const cx_t *p = s_x + at + sym * SPS;
    /* turns per sample = (which - 3.5 + fine / 64) / 25; in 1/64 of 1/1000 turn */
    int32_t step = 40 * (64 * which - 224 + fine), w = 40 * fine * SPS * sym, r = 0, q = 0;
    cx_t y;
    int i;
    step %= 64000;
    if (step < 0) step += 64000;
    w %= 64000;
    if (w < 0) w += 64000;
    for (i = 0; i < SPS; i++) {
        int32_t c = k_ft_w[2 * (w >> 6)], s = k_ft_w[2 * (w >> 6) + 1];
        r += (p[i].i * c + p[i].q * s) >> 10;
        q += (p[i].q * c - p[i].i * s) >> 10;
        w += step;
        if (w >= 64000) w -= 64000;
    }
    y.i = (sym & 1 ? -r : r) >> 6;
    y.q = (sym & 1 ? -q : q) >> 6;
    return y;
}

/* How well the 21 sync symbols fit: each alone, or the 7 of a group in phase. */
static int64_t fit(int at, int fine, int together)
{
    int64_t sum = 0;
    int g, k;
    for (g = 0; g < 3; g++) {
        int64_t r = 0, q = 0;
        for (k = 0; k < 7; k++) {
            cx_t c = tone(at, FT8_SYNC_OFFSET * g + k, kFT8_Costas_pattern[k], fine);
            if (together) { r += c.i; q += c.q; }
            else sum += (int64_t)c.i * c.i + (int64_t)c.q * c.q;
        }
        if (together) sum += r * r + q * q;
    }
    return sum;
}

/* The bits' likelihood from n symbols at a time, + for 1. Mean square 1 becomes 2.8, in 1/16. */
static void likely(int n, int16_t *l)
{
    static int32_t raw[FTX_LDPC_N];
    int half, k, i, b, m, t;
    int64_t sum = 0;
    int32_t scale;
    for (half = 0; half < 2; half++) {
        for (k = 0; k < 29; k += n) {
            const cx_t (*c)[8] = (const cx_t (*)[8])&s_c[(half ? 43 : 7) + k];
            int32_t best[2][9];
            m = 29 - k < n ? 29 - k : n;
            for (b = 0; b < 3 * m; b++) best[0][b] = best[1][b] = 0;
            for (i = 0; i < 1 << 3 * m; i++) {
                cx_t v = { 0, 0 };
                int32_t s;
                for (t = 0; t < m; t++) {
                    const cx_t *p = &c[t][kFT8_Gray_map[i >> 3 * (m - 1 - t) & 7]];
                    v.i += p->i;
                    v.q += p->q;
                }
                s = (int32_t)size(v);
                for (b = 0; b < 3 * m; b++) {
                    int32_t *q = &best[i >> (3 * m - 1 - b) & 1][b];
                    if (s > *q) *q = s;
                }
            }
            for (b = 0; b < 3 * m; b++) raw[87 * half + 3 * k + b] = best[1][b] - best[0][b];
        }
    }
    for (i = 0; i < FTX_LDPC_N; i++) sum += (int64_t)raw[i] * raw[i];
    sum /= FTX_LDPC_N;
    for (scale = 1; (int64_t)scale * scale < sum; scale += 1 + scale / 64) { }
    for (i = 0; i < FTX_LDPC_N; i++) {
        int32_t v = (int32_t)((int64_t)raw[i] * 45 / scale);
        l[i] = (int16_t)HOLD(v, 400);
    }
}

/* Belief propagation, row after row, with the smallest of the others x 0.8. 1: every check fits. */
static int correct(const int16_t *l, uint8_t *bit)
{
    static int16_t e[FTX_LDPC_M][7], t[FTX_LDPC_N];
    int round, m, i;
    for (i = 0; i < FTX_LDPC_N; i++) t[i] = l[i];
    for (m = 0; m < FTX_LDPC_M; m++) for (i = 0; i < 7; i++) e[m][i] = 0;
    for (round = 0; ; round++) {
        int bad = 0;
        for (m = 0; m < FTX_LDPC_M; m++) {
            int x = 0;
            for (i = 0; i < kFTX_LDPC_Num_rows[m]; i++) x ^= t[kFTX_LDPC_Nm[m][i] - 1] > 0;
            bad += x;
        }
        if (!bad) break;
        if (round == ROUNDS) return 0;
        for (m = 0; m < FTX_LDPC_M; m++) {
            int n = kFTX_LDPC_Num_rows[m], a = 32767, b = 32767, at = 0, sign = 0;
            int32_t v[7];
            for (i = 0; i < n; i++) {
                int u;
                v[i] = t[kFTX_LDPC_Nm[m][i] - 1] - e[m][i];
                u = v[i] < 0 ? -v[i] : v[i];
                sign ^= v[i] > 0;
                if (u < a) { b = a; a = u; at = i; } else if (u < b) b = u;
            }
            for (i = 0; i < n; i++) {
                int u = ((i == at ? b : a) * 13) >> 4;
                if (!(sign ^ (v[i] > 0))) u = -u;       /* the others' bits add up to 1: this one is 1 */
                e[m][i] = (int16_t)u;
                v[i] += u;
                t[kFTX_LDPC_Nm[m][i] - 1] = (int16_t)HOLD(v[i], 8000);
            }
        }
    }
    for (i = 0; i < FTX_LDPC_N; i++) bit[i] = t[i] > 0;
    return 1;
}

static int crc_right(const uint8_t *bit, uint8_t *a91)
{
    uint8_t b[12];
    int i, any = 0;
    uint16_t crc;
    for (i = 0; i < 12; i++) b[i] = 0;
    for (i = 0; i < FTX_LDPC_K; i++) { b[i >> 3] |= (uint8_t)(bit[i] << (7 - (i & 7))); any |= bit[i]; }
    for (i = 0; i < 12; i++) a91[i] = b[i];
    crc = ftx_extract_crc(b);
    b[9] &= 0xF8;
    b[10] = 0;
    return any && crc == ftx_compute_crc(b, 96 - 14);
}

/* The message as it was sent, times its strength and phase averaged over a third of a second.
   That is kept once for 20 samples, and drawn straight in between. */
#define SYM  500
#define MANY (FT8_NN * SYM / DOWN)
#define WIDE 13
static int next_phase(uint32_t *phase, const uint8_t *tones, int k, int j)      /* sample j of symbol k */
{
    int32_t t = tones[k ? k - 1 : 0] * k_ff_pulse[j + 2 * SYM] + tones[k] * k_ff_pulse[j + SYM]
              + tones[k < FT8_NN - 1 ? k + 1 : k] * k_ff_pulse[j];
    int w = (int)(((uint64_t)*phase * FT_N) >> 32);
    *phase += (uint32_t)s_freq * 33554u + (uint32_t)(t * 262);  /* 2^32 / 1000 / 128; 2^32 / 500 / 32768 */
    return w;
}

float ff_remove(int16_t *x, const uint8_t *tones)
{
    static cx_t d[MANY], c[MANY];
    int64_t power = 0;
    int some = 0;
    uint32_t phase = 0;
    int i, j, k, pass, at = s_start;
    for (i = 0; i < MANY; i++) d[i].i = d[i].q = 0;
    for (i = 0, k = 0; k < FT8_NN; k++) {
        for (j = 0; j < SYM; j++, i++, at++) {
            int w = next_phase(&phase, tones, k, j);
            int32_t co = k_ft_w[2 * w], s = k_ft_w[2 * w + 1], u, v;
            if (at < 0 || at >= FF_LEN) continue;
            u = x[2 * at];
            v = x[2 * at + 1];
            d[i / DOWN].i += (u * co + v * s) >> 11;
            d[i / DOWN].q += (v * co - u * s) >> 11;
        }
    }
    for (pass = 0; pass < 2; pass++) {
        int64_t r = 0, q = 0;
        int from = 0, to = 0;
        for (i = 0; i < MANY; i++) {
            for (; to < MANY && to <= i + WIDE; to++) { r += d[to].i; q += d[to].q; }
            for (; from < i - WIDE; from++) { r -= d[from].i; q -= d[from].q; }
            c[i].i = (int32_t)(r / (to - from));
            c[i].q = (int32_t)(q / (to - from));
        }
        for (i = 0; i < MANY; i++) d[i] = c[i];
    }
    for (i = 0; i < MANY; i++) {
        int32_t r = d[i].i / (DOWN / 2), q = d[i].q / (DOWN / 2);
        if (s_start + i * DOWN < 0 || s_start + i * DOWN >= FF_LEN) continue;
        power += (int64_t)r * r + (int64_t)q * q;
        some++;
    }
    for (phase = 0, at = s_start, i = 0, k = 0; k < FT8_NN; k++) {
        for (j = 0; j < SYM; j++, i++, at++) {
            int w = next_phase(&phase, tones, k, j), b = (i - DOWN / 2) / DOWN, f = i - DOWN / 2 - b * DOWN;
            int32_t co = k_ft_w[2 * w], s = k_ft_w[2 * w + 1], u, v, r, q;
            if (at < 0 || at >= FF_LEN) continue;
            if (f < 0) f = 0;
            if (b > MANY - 2) { b = MANY - 2; f = DOWN; }
            r = (d[b].i * (DOWN - f) + d[b + 1].i * f) / (DOWN * DOWN);     /* d: sums of 20 */
            q = (d[b].q * (DOWN - f) + d[b + 1].q * f) / (DOWN * DOWN);
            u = x[2 * at] - (int32_t)(((int64_t)r * co - (int64_t)q * s + (1 << 18)) >> 19);
            v = x[2 * at + 1] - (int32_t)(((int64_t)q * co + (int64_t)r * s + (1 << 18)) >> 19);
            x[2 * at] = (int16_t)HOLD(u, 32767);
            x[2 * at + 1] = (int16_t)HOLD(v, 32767);
        }
    }
    return some ? (float)power / (float)some : 0.0f;
}

int ff_decode(const int16_t *x, int start, int bin, uint8_t *a91)
{
    static int16_t l[FTX_LDPC_N];
    static uint8_t bit[FTX_LDPC_N];
    int at = EDGE, fine = 0, i, k, n, hits = 0;
    int64_t best = -1, v;
    take(x, start, bin);
    for (i = EDGE - 12; i <= EDGE + 12; i += 2) {
        for (k = -16; k <= 16; k += 16) if ((v = fit(i, k, 0)) > best) { best = v; at = i; fine = k; }
    }
    n = at;
    for (i = n - 1; i <= n + 1; i += 2) if ((v = fit(i, fine, 0)) > best) { best = v; at = i; }
    for (best = -1, n = fine, k = n - 16; k <= n + 16; k += 2) if ((v = fit(at, k, 1)) > best) { best = v; fine = k; }
    for (i = 0; i < FT8_NN; i++) for (k = 0; k < 8; k++) s_c[i][k] = tone(at, i, k, fine);
    for (i = 0; i < 21; i++) {
        const cx_t *c = s_c[i / 7 * FT8_SYNC_OFFSET + i % 7];
        for (n = 0, k = 1; k < 8; k++) if (size(c[k]) > size(c[n])) n = k;
        hits += n == kFT8_Costas_pattern[i % 7];
    }
    if (hits < 7) return 0;
    s_start = start + (at - EDGE) * DOWN;
    s_freq = 128 * bin + 4 * fine;
    for (n = 1; n <= 3; n++) {
        likely(n, l);
        if (correct(l, bit) && crc_right(bit, a91)) return n;
    }
    return 0;
}
