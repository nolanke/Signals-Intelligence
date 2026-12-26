/* See wspr.h. 25 kS/s -> 375 S/s around 144.4905 MHz; a period is kept, then looked through:
   spectra every half symbol, the places where a signal could be, for each the best start,
   frequency and drift by the sync word, and the sequential decoder. */
#include <math.h>
#include <string.h>
#include "wspr.h"
#include "wspr_tables.h"
#include "kernels.h"

#define TAPS   584                      /* of the filter, at 25 kS/s, for each of its 3 phases */
#define SYM    162
#define LEN    256                      /* samples of a symbol */
#define NFFT   512
#define FRAMES (WP_N / 128 - 3)
#define BINS   300                      /* of 0.73 Hz: 100 Hz each way, 4 Hz of drift, the tones */
#define MID    (BINS / 2)
#define STEP   (375.0f / NFFT)
#define SPAN   137                      /* steps each way in which signals are looked for */
#define SMALL  0.1585f                  /* -8 dB: weaker ones are noise */
#define NBITS  81
#define DELTA  60
#define CYCLES 810000u                  /* the sequential decoder gives up */
#define PI     3.14159265358979323846

void (*wp_breathe)(void);
int32_t g_wp_tried;
static int16_t w_fir[3][TAPS];          /* newest sample last */
static int16_t w_turn[25][2];           /* 3 kHz down */
static int16_t w_sin[1024];             /* Q15 */
static int16_t w_tone[LEN][4];          /* half and one and a half tone spacings: cos, sin, cos, sin */
static float w_tw[NFFT / 2][2], w_win[NFFT];
static int16_t w_old[2 * (TAPS + WP_IN)];
static int16_t w_a[2 * WP_N];
#ifdef _TMS320C6X
#pragma DATA_SECTION(w_b, ".shared")
#pragma DATA_SECTION(w_ps, ".shared")
#pragma DATA_ALIGN(w_a, 8)
#pragma DATA_ALIGN(w_b, 128)
#pragma DATA_ALIGN(w_ps, 128)
#endif
static int16_t w_b[2 * WP_N];
static uint8_t w_ps[FRAMES][BINS + 4];  /* amplitudes, 12 is the noise */
static int16_t *w_new = w_a, *w_full = w_b;
static int w_have, w_run, w_busy;       /* samples in w_new; 1: from the start of a period; 1: in wp_look() */

static void breathe(void) { if (wp_breathe) wp_breathe(); }

void wp_reset(void) { w_have = w_run = 0; }

void wp_setup(void)
{
    int i, k;
    double all = 0, h[3];
    /* Low-pass 180 Hz (Blackman window), 60 dB down from 260 Hz, so that nothing folds back into the
       100 Hz each way; gain 16, as the noise in 200 Hz is far below one step of the filter bank. */
    for (i = 0; i < 3 * TAPS; i++) {
        double t = i - (3 * TAPS - 1) / 2.0, x = 2 * PI * 180.0 / 75000.0 * t, p = 2 * PI * (i + 0.5) / (3 * TAPS);
        all += sin(x) / x * (0.42 - 0.5 * cos(p) + 0.08 * cos(2 * p));
    }
    for (i = 0; i < TAPS; i++) {
        for (k = 0; k < 3; k++) {
            double n = 3 * i + k, t = n - (3 * TAPS - 1) / 2.0, x = 2 * PI * 180.0 / 75000.0 * t, p = 2 * PI * (n + 0.5) / (3 * TAPS);
            h[k] = sin(x) / x * (0.42 - 0.5 * cos(p) + 0.08 * cos(2 * p)) * 3 / all;
            w_fir[k][TAPS - 1 - i] = (int16_t)floor(h[k] * 1048576.0 + 0.5);    /* Q20; the largest is 0.015 */
        }
    }
    for (i = 0; i < 25; i++) {
        w_turn[i][0] = (int16_t)floor(32767 * cos(2 * PI * 3 * i / 25) + 0.5);
        w_turn[i][1] = (int16_t)floor(-32767 * sin(2 * PI * 3 * i / 25) + 0.5);
    }
    for (i = 0; i < 1024; i++) w_sin[i] = (int16_t)floor(32767 * sin(2 * PI * i / 1024) + 0.5);
    for (i = 0; i < LEN; i++) {
        w_tone[i][0] = (int16_t)floor(32767 * cos(PI * i / LEN) + 0.5);
        w_tone[i][1] = (int16_t)floor(32767 * sin(PI * i / LEN) + 0.5);
        w_tone[i][2] = (int16_t)floor(32767 * cos(3 * PI * i / LEN) + 0.5);
        w_tone[i][3] = (int16_t)floor(32767 * sin(3 * PI * i / LEN) + 0.5);
    }
    for (i = 0; i < NFFT / 2; i++) {
        w_tw[i][0] = (float)cos(2 * PI * i / NFFT);
        w_tw[i][1] = (float)-sin(2 * PI * i / NFFT);
    }
    for (i = 0; i < NFFT; i++) w_win[i] = (float)sin(PI * (i + 0.5) / NFFT);
    memset(w_old, 0, sizeof w_old);
    wp_reset();
}

int wp_put(const int16_t *iq, uint32_t pos)
{
    int16_t *x = w_old + 2 * TAPS;
    int i, k, done = 0;
    uint32_t n, m, at;
    for (i = 0; i < 2 * TAPS; i++) w_old[i] = w_old[2 * WP_IN + i];
    for (i = 0, k = (int)(pos % 25u); i < WP_IN; i++) {
        int32_t a = iq[2 * i], b = iq[2 * i + 1], c = w_turn[k][0], s = w_turn[k][1];
        x[2 * i] = (int16_t)((a * c - b * s + 32768) >> 16);        /* halved */
        x[2 * i + 1] = (int16_t)((a * s + b * c + 32768) >> 16);
        if (++k == 25) k = 0;
    }
    /* Output m belongs to input 200 m / 3, less the delay of the filter. */
    for (n = (3 * pos + 199) / 200; ; n++) {
        const int16_t *RESTRICT p, *RESTRICT f;
        int16_t *y;
        int32_t re = 0, im = 0;
        at = 200 * n / 3 - pos;
        if (at >= WP_IN) break;
        m = n % (WP_SLOT * 3 / 200);
        if (m == 0) { w_run = 1; w_have = 0; }
        if (!w_run || m != (uint32_t)w_have || m >= WP_N) continue;
        f = w_fir[200 * n % 3];
        p = x + 2 * ((int)at - TAPS + 1);
#ifdef _TMS320C6X
        #pragma MUST_ITERATE(TAPS, TAPS)
#endif
        for (i = 0; i < TAPS; i++) { re += (p[2 * i] * f[i]) >> 4; im += (p[2 * i + 1] * f[i]) >> 4; }
        re >>= 11; im >>= 11;                           /* 2^-1 * 2^20 / 2^15 = 16 */
        y = w_new + 2 * w_have++;
        y[0] = (int16_t)(re > 32767 ? 32767 : re < -32767 ? -32767 : re);
        y[1] = (int16_t)(im > 32767 ? 32767 : im < -32767 ? -32767 : im);
        if (w_have == WP_N) {
            int16_t *t = w_new;
            w_run = 0;
            if (w_busy) { done = -1; continue; }
            w_new = w_full;
            w_full = t;
            done = 1;
        }
    }
    return done;
}

/* Power of the BINS middle steps of one spectrum, two symbols long. */
static void spectrum(int frame, float *out)
{
    static float x[NFFT][2];
    const int16_t *p = w_full + 256 * frame;
    int i, j, k, n, s;
    for (i = 0; i < NFFT; i++) {
        for (j = 0, k = i, n = 0; n < 9; n++, k >>= 1) j = j << 1 | (k & 1);
        x[j][0] = p[2 * i] * w_win[i];
        x[j][1] = p[2 * i + 1] * w_win[i];
    }
    for (n = 1, s = NFFT / 2; s; n *= 2, s /= 2) {
        for (j = 0; j < n; j++) {
            float c = w_tw[j * s][0], d = w_tw[j * s][1];
            for (i = j; i < NFFT; i += 2 * n) {
                float *a = x[i], *b = x[i + n], u = b[0] * c - b[1] * d, v = b[0] * d + b[1] * c;
                b[0] = a[0] - u; b[1] = a[1] - v;
                a[0] += u; a[1] += v;
            }
        }
    }
    for (i = 0; i < BINS; i++) { const float *a = x[(i - MID) & (NFFT - 1)]; out[i] = a[0] * a[0] + a[1] * a[1]; }
}

/* How well the sync word fits: -1 to 1. at: start, hz: frequency in the middle of the signal,
   drift: from its start to its end, Hz. soft: SYM values for the decoder, or 0. */
static float fit(int at, float hz, float drift, float *soft)
{
    float ss = 0, all = 0;
    int i, k;
    for (i = 0; i < SYM; i++) {
        float p[4];
        int32_t s[8];
        uint32_t ph = 0, step = (uint32_t)(int32_t)((hz + drift / 2 * (i - 81) / 81.0f) * (4294967296.0f / 375.0f));
        int n0 = at + LEN * i;
        const int16_t *RESTRICT x = w_full + 2 * n0;
        if (n0 < 0 || n0 + LEN > WP_N) { if (soft) soft[i] = 0; continue; }
        for (k = 0; k < 8; k++) s[k] = 0;
        for (k = 0; k < LEN; k++) {
            int32_t c = w_sin[((ph >> 22) + 256) & 1023], d = w_sin[ph >> 22], a = x[2 * k], b = x[2 * k + 1];
            int32_t u = (a * c >> 16) + (b * d >> 16), v = (b * c >> 16) - (a * d >> 16);
            const int16_t *RESTRICT t = w_tone[k];
            ph += step;
            s[0] += u * t[0] >> 8; s[1] += v * t[1] >> 8; s[2] += u * t[1] >> 8; s[3] += v * t[0] >> 8;
            s[4] += u * t[2] >> 8; s[5] += v * t[3] >> 8; s[6] += u * t[3] >> 8; s[7] += v * t[2] >> 8;
        }
        for (k = 0; k < 2; k++) {                       /* below the middle, above it */
            const int32_t *q = s + 4 * k;
            float a = (float)q[0], b = (float)q[1], c = (float)q[2], d = (float)q[3];
            p[1 - k] = (float)sqrt((a - b) * (a - b) + (d + c) * (d + c));
            p[2 + k] = (float)sqrt((a + b) * (a + b) + (d - c) * (d - c));
        }
        all += p[0] + p[1] + p[2] + p[3];
        ss += k_wp_sync[i] ? p[1] + p[3] - p[0] - p[2] : p[0] + p[2] - p[1] - p[3];
        if (soft) soft[i] = k_wp_sync[i] ? p[3] - p[1] : p[2] - p[0];
    }
    breathe();
    return all > 0 ? ss / all : -1;
}

static int branch(uint32_t s)                           /* the two bits sent for this state */
{
    uint32_t a = s & 0xF2D05351u, b = s & 0xE4613C47u;
    a ^= a >> 16; a ^= a >> 8; a ^= a >> 4;
    b ^= b >> 16; b ^= b >> 8; b ^= b >> 4;
    return (int)((0x6996u >> (a & 15) & 1u) << 1 | (0x6996u >> (b & 15) & 1u));
}

/* Fano's sequential decoder. sym: 0 to 255 in the order of the code. Returns 1 if it came to the end. */
static int fano(const uint8_t *sym, uint8_t *a)
{
    static struct { int32_t m[4], tm[2], gamma; uint32_t state; int i; } node[NBITS + 1];
    int n = 0, i, b;
    int32_t t = 0, g;
    uint32_t c;
    for (i = 0; i < NBITS; i++) {
        int x = sym[2 * i], y = sym[2 * i + 1];
        for (b = 0; b < 4; b++) node[i].m[b] = k_wp_metric[b & 2 ? 255 - x : x] + k_wp_metric[b & 1 ? 255 - y : y];
    }
    node[0].state = 0;
    node[0].gamma = 0;
    for (c = 0, i = 1; c < CYCLES; c++) {
        if ((c & 4095u) == 4095u) breathe();
        if (i) {                                        /* arrived at a new node */
            int32_t m0, m1;
            b = branch(node[n].state);
            m0 = node[n].m[b];
            m1 = node[n].m[3 ^ b];
            if (n >= NBITS - 31 || m0 > m1) { node[n].tm[0] = m0; node[n].tm[1] = m1; }
            else { node[n].tm[0] = m1; node[n].tm[1] = m0; node[n].state++; }
            node[n].i = 0;
            i = 0;
        }
        g = node[n].gamma + node[n].tm[node[n].i];
        if (g >= t) {
            if (node[n].gamma < t + DELTA) while (g >= t + DELTA) t += DELTA;
            node[n + 1].gamma = g;
            node[n + 1].state = node[n].state << 1;
            if (++n == NBITS) break;
            i = 1;
            continue;
        }
        for (;;) {
            if (n == 0 || node[n - 1].gamma < t) {
                t -= DELTA;
                if (node[n].i) { node[n].i = 0; node[n].state ^= 1u; }
                break;
            }
            if (--n < NBITS - 31 && node[n].i != 1) { node[n].i = 1; node[n].state ^= 1u; break; }
        }
    }
    if (n < NBITS) return 0;
    for (i = 0; i < 7; i++) a[i] = 0;
    for (i = 0; i < 50; i++) a[i / 8] |= (uint8_t)((node[i].state & 1u) << (7 - i % 8));
    return 1;
}

static int decode(int at, float hz, float drift, uint8_t *a)
{
    float s[SYM], sum = 0, sq = 0, f;
    uint8_t sym[SYM];
    int i, j, k, n;
    fit(at, hz, drift, s);
    for (i = 0; i < SYM; i++) { sum += s[i] / SYM; sq += s[i] * s[i] / SYM; }
    f = sq - sum * sum;
    if (f <= 0) return 0;
    f = 50.0f / (float)sqrt(f);
    for (i = 0, sq = 0; i < SYM; i++) {
        float v = s[i] * f;
        s[i] = v = v > 127 ? 127.0f : v < -128 ? -128.0f : v;
        sq += v * v;
    }
    if (sq < 40.6f * 40.6f * SYM) return 0;             /* a few large values only */
    for (i = n = 0; n < SYM; i++) {                     /* sent in the order of the reversed bits */
        for (j = 0, k = 0; k < 8; k++) j |= (i >> k & 1) << (7 - k);
        if (j < SYM) sym[n++] = (uint8_t)(int)(s[j] + 128);
    }
    return fano(sym, a);
}

typedef struct { float hz, snr, drift, sync; int at; } cand_t;

static int look(wp_result_t *out)
{
    static float avg[BINS], row[BINS], sm[2 * SPAN + 1], so[2 * SPAN + 1];
    static cand_t cand[2 * SPAN + 1];
    const int n = 2 * SPAN + 1;
    float noise, scale;
    int i, j, k, d, nc = 0, found = 0;
    g_wp_tried = 0;
    for (i = 0; i < BINS; i++) avg[i] = 0;
    for (i = 0; i < FRAMES; i++) {
        spectrum(i, row);
        for (j = 0; j < BINS; j++) avg[j] += row[j];
        breathe();
    }
    for (i = 0; i < n; i++) {
        for (k = -3, sm[i] = 0; k <= 3; k++) sm[i] += avg[MID - SPAN + i + k];
        so[i] = sm[i];
    }
    for (k = n / 2; k; k /= 2) {
        for (i = k; i < n; i++) {
            float v = so[i];
            for (j = i; j >= k && so[j - k] > v; j -= k) so[j] = so[j - k];
            so[j] = v;
        }
    }
    noise = so[(n * 3) / 10];
    if (noise <= 0) return 0;
    scale = 12.0f / (float)sqrt(noise / (7.0f * FRAMES));
    for (i = 0; i < FRAMES; i++) {
        spectrum(i, row);
        for (j = 0; j < BINS; j++) { float v = (float)sqrt(row[j]) * scale + 0.5f; w_ps[i][j] = (uint8_t)(v > 255 ? 255 : (int)v); }
        breathe();
    }
    for (i = 0; i < n; i++) { sm[i] = sm[i] / noise - 1; if (sm[i] < SMALL) sm[i] = 0.1f * SMALL; }
    for (i = 1; i < n - 1; i++) {
        if (sm[i] <= sm[i - 1] || sm[i] <= sm[i + 1]) continue;
        for (j = nc++; j > 0 && cand[j - 1].snr < sm[i]; j--) cand[j] = cand[j - 1];        /* the strongest first */
        cand[j].snr = sm[i];
        cand[j].hz = (float)(i - SPAN);
    }
    for (j = 0; j < nc; j++) {
        cand_t *c = cand + j;
        int mid = MID + (int)c->hz, f, at, best = 0, up = 0;
        float s, p, m, hz, top = -1;
        for (f = mid - 2; f <= mid + 2; f++) {
            for (d = -4; d <= 4; d++) {
                uint16_t col[SYM];
                for (k = 0; k < SYM; k++) col[k] = (uint16_t)(f + (int)((k - 81) / 81.0f * d / (2 * 0.732421875f)));
                for (at = -10; at < 22; at++) {
                    int32_t ss = 0, all = 0;
                    for (k = 0; k < SYM; k++) {
                        const uint8_t *q;
                        int r = at + 2 * k, a, b;
                        if (r < 0 || r >= FRAMES) continue;
                        q = w_ps[r] + col[k];
                        a = q[-1] + q[3];
                        b = q[-3] + q[1];
                        ss += k_wp_sync[k] ? a - b : b - a;
                        all += a + b;
                    }
                    s = all ? (float)ss / (float)all : -1;
                    if (s > top) { top = s; best = at; up = d; c->hz = (f - MID) * STEP; }
                }
                breathe();
            }
        }
        c->at = 128 * (best + 1);
        c->drift = (float)up;
        for (k = -128, best = c->at, top = -1; k <= 128; k += 64) { s = fit(c->at + k, c->hz, c->drift, 0); if (s > top) { top = s; best = c->at + k; } }
        c->at = best;
        for (k = -2, hz = c->hz, top = -1; k <= 2; k++) { s = fit(c->at, hz + 0.25f * k, c->drift, 0); if (s > top) { top = s; c->hz = hz + 0.25f * k; } }
        p = fit(c->at, c->hz, c->drift + 0.5f, 0);
        m = fit(c->at, c->hz, c->drift - 0.5f, 0);
        if (p > top) { c->drift += 0.5f; top = p; } else if (m > top) { c->drift -= 0.5f; top = m; }
        if (top > 0.10f) {
            for (k = -32, best = c->at, d = c->at, top = -1; k <= 32; k += 16) { s = fit(d + k, c->hz, c->drift, 0); if (s > top) { top = s; best = d + k; } }
            c->at = best;
            for (k = -2, hz = c->hz, top = -1; k <= 2; k++) { s = fit(c->at, hz + 0.05f * k, c->drift, 0); if (s > top) { top = s; c->hz = hz + 0.05f * k; } }
        }
        c->sync = top;
        if (top <= 0.12f) continue;
        for (k = 0; k < j; k++) if (cand[k].sync > 0.12f && fabs(cand[k].hz - c->hz) < 0.05 && cand[k].at - c->at < 16 && c->at - cand[k].at < 16) break;
        if (k < j) { c->sync = 0; continue; }           /* found from another place already */
        g_wp_tried++;
        for (i = 0; i <= 16; i++) {
            wp_result_t *o = out + found;
            if (!decode(c->at + (i & 1 ? -4 : 4) * (i + (i & 1)), c->hz, c->drift, o->a)) continue;
            for (k = 0; k < found; k++) if (!memcmp(out[k].a, o->a, 7)) break;
            if (k < found) break;
            o->hz = c->hz;
            o->drift = c->drift * (60.0f / 110.6f);
            o->snr = 10 * (float)log10(c->snr) - 26.3f;
            o->sync = c->sync;
            o->ms = (int32_t)((c->at - 375) * (1000.0f / 375.0f)) - (int32_t)(TAPS / 2 / 25);
            found++;
            break;
        }
        if (found == WP_MAX) break;
    }
    return found;
}

int wp_look(wp_result_t *out)
{
    int n;
    w_busy = 1;
    n = look(out);
    w_busy = 0;
    return n;
}
