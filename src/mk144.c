/* MSK144, for meteor scatter: messages of 72 ms at 2000 Bd, sent over and over for 15 s, of
   which a meteor's trail returns some. The method, the sync word and the LDPC code are those
   of WSJT-X (msk144spd.f90, msk144sync.f90, msk144decodeframe.f90, bpdecode128_90.f90; GPL v3,
   Copyright (C) 2001-2024 by Joe Taylor, K1JT, Steve Franke, K9AN, and others), written anew
   in whole numbers for the C64x+. In: a step of the filter bank at 25 kS/s. It is taken to
   8 kS/s, 4 samples to a bit. Every 0.29 s the last 0.58 s are searched: the square of
   the signal has lines 1000 Hz above and below its middle, which show where a message may be and how
   far off frequency it is; there the sync words give the start, in one frame or the sum of up to 3. */
#include <math.h>
#include <string.h>
#include "mk144.h"
#define FRAME 576                       /* samples: 144 bits */
#define SPAN  (8 * FRAME)               /* looked at together */
#define HOP   (4 * FRAME)
#define RING  8192
#define STEP  144
#define STEPS ((SPAN - FRAME) / STEP + 1)
#define TOL   29                        /* bins of 13.9 Hz of the square: 200 Hz off frequency */
#define LINE  72                        /* 1000 Hz */
#define PH    8
#define TAPS  104                       /* at 25 kS/s */
#define N     128
#define K     90
#define M     (N - K)
#define CANDS 5
#define PI    3.14159265358979

static const uint8_t k_mn[3 * N] = {    /* the 3 checks each bit is in */
    20, 33, 35, 0, 7, 27, 1, 8, 36, 2, 6, 18, 3, 15, 31, 1, 4, 21, 5, 12, 24, 9, 30, 32,
    10, 23, 26, 11, 14, 22, 13, 17, 25, 16, 19, 28, 16, 29, 33, 5, 33, 34, 0, 9, 29, 2, 17, 22,
    3, 11, 24, 4, 27, 35, 6, 13, 20, 7, 14, 30, 8, 26, 31, 10, 18, 34, 12, 15, 36, 19, 23, 37,
    20, 21, 25, 11, 28, 32, 0, 16, 34, 1, 27, 29, 2, 9, 31, 3, 7, 35, 4, 18, 28, 5, 19, 26,
    6, 21, 36, 8, 10, 32, 12, 23, 25, 13, 30, 33, 14, 15, 24, 12, 17, 37, 7, 19, 22, 0, 31, 32,
    1, 16, 18, 2, 23, 33, 3, 6, 37, 4, 10, 30, 5, 17, 20, 8, 14, 35, 9, 15, 27, 11, 25, 29,
    13, 26, 28, 21, 24, 34, 22, 29, 31, 3, 10, 36, 0, 13, 22, 1, 7, 24, 2, 12, 26, 4, 9, 36,
    5, 15, 30, 6, 14, 17, 8, 21, 23, 11, 18, 35, 16, 25, 37, 19, 20, 32, 19, 27, 34, 3, 28, 33,
    0, 25, 35, 1, 22, 33, 2, 8, 37, 4, 5, 16, 6, 26, 34, 7, 13, 31, 9, 14, 21, 10, 17, 28,
    11, 12, 27, 15, 18, 32, 20, 24, 30, 23, 29, 36, 0, 2, 20, 1, 17, 30, 3, 5, 8, 4, 7, 32,
    6, 28, 31, 9, 12, 18, 10, 21, 22, 11, 26, 33, 13, 14, 29, 15, 26, 37, 16, 27, 36, 19, 24, 25,
    4, 23, 34, 2, 5, 35, 0, 11, 30, 1, 3, 32, 2, 15, 29, 0, 1, 23, 4, 22, 26, 5, 27, 31,
    6, 16, 35, 7, 21, 37, 8, 17, 19, 9, 20, 28, 10, 12, 33, 3, 13, 19, 10, 29, 37, 13, 34, 36,
    14, 18, 25, 2, 27, 28, 6, 7, 8, 4, 17, 33, 12, 14, 16, 11, 15, 34, 9, 22, 24, 18, 20, 36,
    16, 26, 30, 23, 24, 35, 0, 17, 18, 5, 25, 32, 21, 30, 31, 2, 19, 21, 3, 20, 26, 1, 12, 28,
    5, 6, 11, 14, 23, 31, 8, 24, 29, 22, 36, 37, 4, 15, 25, 10, 13, 27, 32, 35, 37, 7, 9, 34
};
static const uint8_t k_sync[8] = { 0, 1, 1, 1, 0, 0, 1, 0 };
static int16_t s_fir[PH][TAPS], s_sin[1024], s_pulse[8], s_lo[50];
static uint8_t s_nm[M][11], s_nr[M];
static int16_t s_old[2 * (TAPS - 1)], s_y[2 * RING];
static int s_mix, s_frac;               /* place in the oscillator; of the next output, 1/8 sample */
static uint32_t s_n, s_done;            /* samples made; the end of what was searched */
static int16_t w_x[2 * SPAN], w_c[2 * FRAME];
static float s_noise;
void (*mk_breathe)(void);               /* called every few ms: the core has other work too */

static int cosine(uint32_t p) { return s_sin[((p >> 22) + 256) & 1023]; }
static int sine(uint32_t p) { return s_sin[p >> 22]; }

void mk_reset(void)
{
    memset(s_old, 0, sizeof s_old);
    s_mix = s_frac = 0;
    s_n = s_done = 0;
    s_noise = -1;
}

void mk_setup(void)
{
    int i, j;
    double sum = 0;
    for (i = 0; i < 1024; i++) s_sin[i] = (int16_t)floor(16384.0 * sin(2 * PI * i / 1024) + 0.5);
    for (i = 0; i < 8; i++) s_pulse[i] = (int16_t)floor(1024.0 * sin(PI * i / 8) + 0.5);
    for (i = 0; i < 25; i++) {                          /* up by 1000 Hz */
        s_lo[2 * i] = (int16_t)floor(16384.0 * cos(2 * PI * i / 25) + 0.5);
        s_lo[2 * i + 1] = (int16_t)floor(16384.0 * sin(2 * PI * i / 25) + 0.5);
    }
    for (i = 0; i < PH * TAPS; i++) {                   /* 1500 Hz to both sides */
        double t = i - (PH * TAPS - 1) / 2.0, w = 2 * PI * (i + 0.5) / (PH * TAPS);
        sum += sin(2 * PI * 1500.0 / 200000.0 * t) / t * (0.54 - 0.46 * cos(w));
    }
    for (i = 0; i < PH * TAPS; i++) {
        double t = i - (PH * TAPS - 1) / 2.0, w = 2 * PI * (i + 0.5) / (PH * TAPS);
        s_fir[PH - 1 - i % PH][TAPS - 1 - i / PH] = (int16_t)floor(32768.0 * PH * sin(2 * PI * 1500.0 / 200000.0 * t) / t * (0.54 - 0.46 * cos(w)) / sum + 0.5);
    }
    memset(s_nr, 0, sizeof s_nr);
    for (i = 0; i < N; i++) for (j = 0; j < 3; j++) { int m = k_mn[3 * i + j]; s_nm[m][s_nr[m]++] = (uint8_t)i; }
    mk_reset();
}

/* 640 samples at 25 kS/s, I and Q. */
void mk_put(const int16_t *iq)
{
    static int16_t x[2 * (TAPS - 1 + 640)];
    int k, j;
    for (k = 0; k < 2 * (TAPS - 1); k++) x[k] = s_old[k];
    for (k = 0; k < 640; k++) {
        int32_t i = iq[2 * k], q = iq[2 * k + 1], c = s_lo[2 * s_mix], s = s_lo[2 * s_mix + 1];
        x[2 * (TAPS - 1 + k)] = (int16_t)((i * c - q * s + (1 << 14)) >> 15);           /* halved: it may turn into a corner */
        x[2 * (TAPS - 1 + k) + 1] = (int16_t)((i * s + q * c + (1 << 14)) >> 15);
        if (++s_mix == 25) s_mix = 0;
    }
    for (k = s_frac; k < 640 * PH; k += 25) {
        const int16_t *p = x + 2 * (k / PH), *h = s_fir[k % PH];
        int32_t a = 1 << 14, b = 1 << 14;
        for (j = 0; j < TAPS; j++) { a += p[2 * j] * h[j]; b += p[2 * j + 1] * h[j]; }
        a >>= 15;
        b >>= 15;
        j = (int)(2 * (s_n++ % RING));
        s_y[j] = (int16_t)(a > 32767 ? 32767 : a < -32768 ? -32768 : a);
        s_y[j + 1] = (int16_t)(b > 32767 ? 32767 : b < -32768 ? -32768 : b);
    }
    s_frac = k - 640 * PH;
    for (k = 0; k < 2 * (TAPS - 1); k++) s_old[k] = x[2 * 640 + k];
}

/* The sum-product decoder in its min-sum form. l: 128 soft bits, positive for 1. Returns the
   number of bits changed, or -1. */
static int ldpc(const int16_t *l, uint8_t *bit)
{
    static int16_t e[M][11];
    static int32_t z[N];
    int it, i, j, k, hard = 0;
    memset(e, 0, sizeof e);
    for (i = 0; i < N; i++) z[i] = l[i];
    for (it = 0; it < 20; it++) {
        int bad = 0;
        for (j = 0; j < M; j++) {                       /* a check at a time, with what the others just said */
            int32_t m1 = 0x7FFFFFFF, m2 = 0x7FFFFFFF, v[11];
            int at = 0, neg = 0;
            for (k = 0; k < s_nr[j]; k++) {
                int32_t a;
                v[k] = z[s_nm[j][k]] - e[j][k];
                a = v[k] < 0 ? -v[k] : v[k];
                neg ^= v[k] < 0;
                if (a < m1) { m2 = m1; m1 = a; at = k; } else if (a < m2) m2 = a;
            }
            for (k = 0; k < s_nr[j]; k++) {
                int32_t a = (k == at ? m2 : m1) * 13 >> 4;
                if (a > 8000) a = 8000;
                /* An even number of ones is right, and ones are positive here. */
                if ((neg ^ (v[k] < 0)) ^ (s_nr[j] & 1)) a = -a;
                e[j][k] = (int16_t)a;
                z[s_nm[j][k]] = v[k] + a;
            }
        }
        for (i = 0; i < N; i++) bit[i] = z[i] > 0;
        for (j = 0; j < M && !bad; j++) {
            int p = 0;
            for (k = 0; k < s_nr[j]; k++) p ^= bit[s_nm[j][k]];
            bad = p;
        }
        if (!bad) {
            for (i = 0; i < N; i++) hard += bit[i] != (l[i] > 0);
            return hard;
        }
    }
    return -1;
}

static int crc_ok(const uint8_t *bit)
{
    uint32_t r = 0, got = 0;
    int i;
    for (i = 0; i < 96; i++) {                          /* 77 bits, then zeros */
        r = r << 1 | (uint32_t)(i < 77 ? bit[i] : 0);
        if (r & 0x2000u) r ^= 0x2000u | 0x15D7u;
    }
    for (i = 77; i < 90; i++) got = got << 1 | bit[i];
    return (r & 0x1FFFu) == got;
}

/* A frame that begins at sample s of w_c, which goes round. */
static int frame(int s, mk_result_t *o)
{
    static float soft[144];
    int16_t l[N];
    uint8_t bit[N];
    float ph, c, d, mean = 0, sq = 0;
    int32_t a = 0, b = 0;
    int i, k, bad = 0, t;
#define AT(k) (2 * ((s + (k) + FRAME) % FRAME))
    /* The phase, from both sync words; odd bits are in Q, half a bit early. */
    for (t = 0; t < 2; t++) for (i = 0; i < 8; i++) for (k = 0; k < 8; k++) {
        int at = AT(t * 224 + 4 * i - 4 + k), p = s_pulse[k];
        if ((!i && k < 4) || (i == 7 && k > 3)) continue;
        if (!k_sync[i]) p = -p;
        if (i & 1) { a += (w_c[at] * p) >> 10; b += (w_c[at + 1] * p) >> 10; }
        else { a += (w_c[at + 1] * p) >> 10; b -= (w_c[at] * p) >> 10; }
    }
    ph = (float)atan2(b, a);
    c = (float)cos(ph);
    d = (float)sin(ph);
    for (i = 0; i < 144; i++) {
        int32_t x = 0, y = 0;
        for (k = 1; k < 8; k++) {
            int at = AT(4 * i - 4 + k);
            x += w_c[at] * s_pulse[k] >> 4;
            y += w_c[at + 1] * s_pulse[k] >> 4;
        }
        soft[i] = i & 1 ? x * c + y * d : y * c - x * d;
        mean += soft[i];
        sq += soft[i] * soft[i];
    }
    for (i = 0; i < 8; i++) bad += ((soft[i] >= 0) != k_sync[i]) + ((soft[56 + i] >= 0) != k_sync[i]);
    if (bad > 4) return 0;
    mean /= 144;
    sq = (float)sqrt(sq / 144 - mean * mean);
    if (sq <= 0) return 0;
    for (i = 0; i < N; i++) l[i] = (int16_t)(soft[i < 48 ? i + 8 : i + 16] / sq * 256.0f);
    o->hard = ldpc(l, bit);
    if (o->hard < 0 || o->hard >= 18 || !crc_ok(bit)) return 0;
    memset(o->a77, 0, sizeof o->a77);
    for (i = 0; i < 77; i++) if (bit[i]) o->a77[i / 8] |= (uint8_t)(128 >> (i & 7));
    o->sync = bad;
    return 1;
}

/* The frames of w_x + at chosen by mask, hz off frequency, summed into w_c, turned back and halved
   until they fit. */
static void gather(int at, float hz, int mask)
{
    static int32_t s[2 * FRAME];
    uint32_t step = (uint32_t)(int32_t)(hz * (4294967296.0 / 8000.0)), p;
    int f, k, n = 0;
    memset(s, 0, sizeof s);
    for (f = 0; f < 3; f++) {
        if (!(mask >> f & 1)) continue;
        n++;
        p = step * (uint32_t)(f * FRAME);
        for (k = 0; k < FRAME; k++, p += step) {
            const int16_t *x = w_x + 2 * (at + f * FRAME + k);
            int32_t c = cosine(p), d = sine(p);
            s[2 * k] += (x[0] * c + x[1] * d) >> 14;
            s[2 * k + 1] += (x[1] * c - x[0] * d) >> 14;
        }
    }
    for (k = 0; k < 2 * FRAME; k++) w_c[k] = (int16_t)(n == 1 ? s[k] : s[k] / 2);
}

/* How well the two sync words fit at each place, best two into at[]. */
static float fit(int *at)
{
    static float q[FRAME];
    static int16_t d[2 * (FRAME + 28)];
    float best = 0;
    int k, i, j, n;
    for (k = 0; k < 2 * FRAME; k++) d[k] = (int16_t)((w_c[k] + w_c[(k + 448) % (2 * FRAME)]) >> 1);
    for (k = 0; k < 56; k++) d[2 * FRAME + k] = d[k];
    for (k = 0; k < FRAME; k++) {
        int32_t a = 0, b = 0;
        const int16_t *x = d + 2 * k;
        for (i = 0; i < 28; i++) {
            /* Q: bits 0, 2, 4, 6, from 4 samples before; I: bits 1, 3, 5, 7. */
            int e = (i + 4) / 8, o = i / 8, pq, pi;
            pq = e < 4 ? s_pulse[(i + 4) % 8] : 0;
            pi = s_pulse[i % 8];
            if (e < 4 && !k_sync[2 * e]) pq = -pq;
            if (!k_sync[2 * o + 1]) pi = -pi;
            a += (x[2 * i] * pi + x[2 * i + 1] * pq) >> 6;
            b += (x[2 * i + 1] * pi - x[2 * i] * pq) >> 6;
        }
        q[k] = (float)a * a + (float)b * b;
    }
    for (n = 0; n < 2; n++) {
        for (j = 0, k = 1; k < FRAME; k++) if (q[k] > q[j]) j = k;
        if (!n) best = q[j];
        at[n] = j;
        for (k = -5; k <= 5; k++) q[(j + k + FRAME) % FRAME] = 0;
    }
    return best;
}

/* Looks at the last 0.58 s if there is something new. 0: nothing to do, 1: looked, 2: a message in o. */
int mk_look(mk_result_t *o)
{
    static float met[STEPS], rat[STEPS], off[STEPS], srt[STEPS];
    static int16_t z[2 * FRAME];
    static const uint8_t k_mask[6] = { 2, 1, 4, 3, 6, 7 };
    float power = 0, top = 0, floor_ = 0, g;
    uint32_t from;
    int i, k, s, n = 0, cand[CANDS];
    if (s_n < SPAN || s_n - s_done < HOP) return 0;
    s_done = s_done ? s_done + HOP : s_n;
    if (s_n - s_done > RING - SPAN - 512) s_done = s_n;                 /* too late */
    from = s_done - SPAN;
    for (s = 0; s < 8; s++) {
        float p = 0;
        for (k = 0; k < FRAME; k++) {
            i = (int)(2 * ((from + (uint32_t)(s * FRAME + k)) % RING));
            p += (float)(s_y[i] * s_y[i] + s_y[i + 1] * s_y[i + 1]);
        }
        power += p / 8;
        if (p > top) top = p;
    }
    if (power < 1) return 1;
    g = 3000.0f / (float)sqrt(power / FRAME);
    if (g > 500) g = 500;
    {
        int sh = 0;
        int32_t m;
        while (g < 16384 && sh < 14) { g *= 2; sh++; }
        m = (int32_t)g;
        if (m > 32767) m = 32767;
        for (k = 0; k < SPAN; k++) {
            int32_t a, b;
            i = (int)(2 * ((from + (uint32_t)k) % RING));
            a = (s_y[i] * m) >> sh;
            b = (s_y[i + 1] * m) >> sh;
            w_x[2 * k] = (int16_t)(a > 23000 ? 23000 : a < -23000 ? -23000 : a);
            w_x[2 * k + 1] = (int16_t)(b > 23000 ? 23000 : b < -23000 ? -23000 : b);
        }
    }
    for (s = 0; s < STEPS; s++) {
        float best = 0, br = 0, bo = 0;
        int side, b;
        if (mk_breathe) mk_breathe();
        for (k = 0; k < FRAME; k++) {
            int32_t a = w_x[2 * (s * STEP + k)], c = w_x[2 * (s * STEP + k) + 1];
            int32_t re = (a * a - c * c) >> 15, im = (a * c) >> 14;
            int e = k < 8 ? k : k >= FRAME - 8 ? FRAME - 1 - k : 8;
            z[2 * k] = (int16_t)(re * e >> 3);
            z[2 * k + 1] = (int16_t)(im * e >> 3);
        }
        for (side = -1; side <= 1; side += 2) {
            static float pr[2 * TOL + 3], xr[2 * TOL + 3], xi[2 * TOL + 3];
            float all = 0, d, dr, di, nr, ni;
            int at = 1;
            for (b = 0; b < 2 * TOL + 3; b++) {
                uint32_t step = (uint32_t)(int32_t)((side * LINE + b - TOL - 1) * (4294967296.0 / FRAME)), p = 0;
                int32_t re = 0, im = 0;
                for (k = 0; k < FRAME; k++, p += step) {
                    int32_t c = cosine(p), v = sine(p);
                    re += (z[2 * k] * c + z[2 * k + 1] * v) >> 14;
                    im += (z[2 * k + 1] * c - z[2 * k] * v) >> 14;
                }
                xr[b] = (float)re;
                xi[b] = (float)im;
                pr[b] = xr[b] * xr[b] + xi[b] * xi[b];
                if (b && b < 2 * TOL + 2) { all += pr[b]; if (pr[b] > pr[at]) at = b; }
            }
            d = pr[at] / ((all - pr[at]) / (2 * TOL) + 1.0f);
            if (d > br) br = d;
            if (pr[at] > best) {
                best = pr[at];
                nr = xr[at - 1] - xr[at + 1];
                ni = xi[at - 1] - xi[at + 1];
                dr = 2 * xr[at] - xr[at - 1] - xr[at + 1];
                di = 2 * xi[at] - xi[at - 1] - xi[at + 1];
                d = dr * dr + di * di;
                d = d > 0 ? -(nr * dr + ni * di) / d : 0;
                if (d > 1) d = 1;
                if (d < -1) d = -1;
                bo = (at - TOL - 1 + d) * (8000.0f / FRAME / 2);
            }
        }
        met[s] = srt[s] = best;
        rat[s] = br;
        off[s] = bo;
    }
    for (i = 1; i < STEPS; i++) { g = srt[i]; for (k = i; k && srt[k - 1] > g; k--) srt[k] = srt[k - 1]; srt[k] = g; }
    floor_ = srt[STEPS / 4 - 1] + 1;
    for (i = 0; i < CANDS; i++) {
        for (s = 0, k = 1; k < STEPS; k++) if (met[k] > met[s]) s = k;
        if (met[s] < 3 * floor_) break;
        met[s] = 0;
        cand[n++] = s;
    }
    for (i = 0; n < 3 && i < CANDS; i++) {
        for (s = 0, k = 1; k < STEPS; k++) if (rat[k] > rat[s]) s = k;
        if (rat[s] < 12) break;
        rat[s] = 0;
        for (k = 0; k < n && cand[k] != s; k++) { }
        if (k == n) cand[n++] = s;
    }
    for (i = 0; i < n; i++) {
        int at = cand[i] * STEP - FRAME, m, f, c, t, place[2], bp[2] = { 0, 0 };
        if (at < 0) at = 0;
        if (at > SPAN - 3 * FRAME) at = SPAN - 3 * FRAME;
        for (m = 0; m < 6; m++) {
            float b = 0, bh = 0;
            for (f = -4; f <= 4; f++) {
                if (mk_breathe) mk_breathe();
                gather(at, off[cand[i]] + 2 * f, k_mask[m]);
                g = fit(place);
                if (g > b) { b = g; bh = off[cand[i]] + 2 * f; bp[0] = place[0]; bp[1] = place[1]; }
            }
            gather(at, bh, k_mask[m]);
            for (c = 0; c < 2; c++) for (t = 0; t < 3; t++) {
                if (!frame((bp[c] + (t == 1 ? -1 : t == 2) + FRAME) % FRAME, o)) continue;
                o->hz = bh;
                o->at = from + (uint32_t)(cand[i] * STEP + FRAME / 2);
                o->frames = (k_mask[m] & 1) + (k_mask[m] >> 1 & 1) + (k_mask[m] >> 2);
                g = s_noise > 0 ? top / s_noise - 1 : 1;
                o->snr = 10.0f * (float)log10(g > 0.1f ? g : 0.1f) + 0.8f;          /* 3000 Hz pass the filter, not 2500 */
                return 2;
            }
        }
    }
    if (s_noise < 0) s_noise = power;
    else if (power > s_noise) s_noise = 0.9f * s_noise + 0.1f * power;
    else s_noise = power;
    return 1;
}
