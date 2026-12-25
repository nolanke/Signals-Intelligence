/* Upper sideband voice on core 4, tuned by itself. In: the 144.300 MHz step of the
   filter bank at 25 kS/s, or that of 144.325 for the net on 144.330. Stations are up to 1 kHz off. All is kept for SB_LOOK blocks
   (6 s), so the tuning is known before the audio is made.
   How: a voice has harmonics at multiples of its pitch, above a carrier that is not
   sent. The spacing gives the pitch whatever the tuning; the tuning is where all the
   harmonics are multiples of it. That repeats every pitch step, but the pitch of
   speech moves, so over seconds only the right one fits. Nothing here is specific to a
   word or a language. Integers, and float only for plain sums, so that the PC and the
   DSP agree. Portable C89. */
#include "kernels.h"            /* RESTRICT */
#include "platform.h"
#include "rxlink.h"
#include "share.h"
#include "ssb_tables.h"

#define N12    320                      /* samples of a block at 12.5 kS/s */
#define KEPT   256                      /* blocks */
#define FRAMES 256                      /* one for each block, for the tuning */
#define N6     160                      /* samples of a block at 6.25 kS/s */
#define WIN    512                      /* samples of a frame: 82 ms */
#define LG     12                       /* the lags are at 25 kS/s: a transform of 4096 */
#define LAGS   1434
#define MAGS   1002                     /* 3 times the longest pitch period */
#define LATE   8                        /* frames after which the pitch is decided */
#define HELD   10
#define BAND   384                      /* +-2.34 kHz in steps of 6.1 Hz */
#define GROUPS 192                      /* of 4 steps, from -850 to 3850 Hz */
#define PARTS  32                       /* spectra of 8 frames each */
#define JUMP   82                       /* pitch changes cost 0.02 a step */
#define CAP    1024                     /* and 0.25 at most: a new word */
#define VMIN   205                      /* 0.05: not voiced */
#define NEAR   40                       /* 1 s */
#define COMB   6                        /* harmonics of the pitch period used */
#ifndef _TMS320C6X
rx_block_t g_sb_in[RX_IN];
#endif

static int32_t s_x[2 * (SB_TAPS1 - 2 + RX_BLK)];
static int16_t s_iq[KEPT][2 * N12];
static int32_t s_y[2 * (SB_TAPS2 - 2 + N12)];
static int16_t s_z[2 * 1024];           /* 6.25 kS/s, the middle at +1500 Hz */
static int32_t s_f[2 << LG];
static int16_t s_r[HELD][2 * LAGS];
static int16_t s_v[HELD][SB_PITCH];
static uint8_t s_from[HELD][SB_PITCH];
static int32_t s_best[SB_PITCH];
static int8_t s_e[FRAMES][SB_TUNES];    /* how well each tuning fits, 127 = 1 */
static int16_t s_w[FRAMES];             /* how clearly voiced, 4096 = 1 */
static float s_g[HELD][GROUPS];         /* spectra of the last frames */
static float s_p[PARTS][GROUPS];        /* spectrum of the voiced parts */
static uint32_t s_n, s_block, s_next;   /* blocks since the start; last number; next record */
static int s_quiet;                     /* decisions without a voice, one in 4 blocks */
static int s_tune, s_sure;              /* index of the tuning now: SB_ZERO is none */
static sb_stat_t s_stat;

static int32_t sine(uint32_t ph) { return k_sb_sin[ph >> 20]; }
static int32_t cosine(uint32_t ph) { return k_sb_sin[(ph + 0x40000000u) >> 20]; }

static uint32_t root(uint32_t v)
{
    uint32_t r = 0, b = 1u << 30;
    while (b > v) b >>= 2;
    while (b) {
        if (v >= r + b) { v -= r + b; r = (r >> 1) + b; }
        else r >>= 1;
        b >>= 2;
    }
    return r;
}

/* In place, not scaled. up: e^(+j...). */
static void fft(int32_t *RESTRICT x, int lg, int up)
{
    int n = 1 << lg, i, j = 0, k, h;
    for (i = 1; i < n; i++) {
        int b = n >> 1;
        while (j & b) { j ^= b; b >>= 1; }
        j |= b;
        if (i < j) {
            int32_t a = x[2 * i], c = x[2 * i + 1];
            x[2 * i] = x[2 * j]; x[2 * i + 1] = x[2 * j + 1];
            x[2 * j] = a; x[2 * j + 1] = c;
        }
    }
    for (h = 1; h < n; h *= 2) {
        for (k = 0; k < h; k++) {
            uint32_t ph = (uint32_t)k * (0x80000000u / (uint32_t)h);
            int32_t wr = cosine(ph), wi = up ? sine(ph) : -sine(ph);
            for (i = k; i < n; i += 2 * h) {
                int32_t *RESTRICT a = x + 2 * i, *RESTRICT b = x + 2 * (i + h);
                int32_t re = (int32_t)(((int64_t)b[0] * wr - (int64_t)b[1] * wi + 16384) >> 15);
                int32_t im = (int32_t)(((int64_t)b[0] * wi + (int64_t)b[1] * wr + 16384) >> 15);
                b[0] = a[0] - re; b[1] = a[1] - im;
                a[0] += re; a[1] += im;
            }
        }
    }
}

/* Spectrum of the newest 82 ms into a[]: amplitudes over the usual noise, the
   strongest below 32768. Returns the exponent that was taken out. */
static int spectrum(int32_t *a)
{
    uint32_t at = s_n * N6 - WIN, all = 0;
    int i, up = 0, down = 0, lo = 0, hi = 65535;
    for (i = 0; i < 2 * 1024; i++) s_f[i] = 0;
    for (i = 0; i < WIN; i++) {
        const int16_t *z = s_z + 2 * ((at + (uint32_t)i) & 1023);
        all |= (uint32_t)(z[0] < 0 ? -z[0] : z[0]) | (uint32_t)(z[1] < 0 ? -z[1] : z[1]);
    }
    if (!all) { for (i = 0; i <= 2 * BAND; i++) a[i] = 0; return 0; }
    while (all << up < 16384u) up++;
    for (i = 0; i < WIN; i++) {
        const int16_t *z = s_z + 2 * ((at + (uint32_t)i) & 1023);
        int32_t w = (32768 - cosine((uint32_t)i << 23)) >> 1;
        s_f[2 * i] = ((z[0] * (1 << up)) * w) >> 14;    /* 15 + 1 + 15 bits */
        s_f[2 * i + 1] = ((z[1] * (1 << up)) * w) >> 14;
    }
    fft(s_f, 10, 0);
    all = 0;
    for (i = -BAND; i <= BAND; i++) {
        const int32_t *p = s_f + 2 * (i & 1023);
        all |= (uint32_t)(p[0] < 0 ? -p[0] : p[0]) | (uint32_t)(p[1] < 0 ? -p[1] : p[1]);
    }
    while (all >> down > 23169u) down++;                /* 32767 / sqrt 2 */
    for (i = -BAND; i <= BAND; i++) {
        const int32_t *p = s_f + 2 * (i & 1023);
        int32_t re = p[0] >> down, im = p[1] >> down;
        a[i + BAND] = (int32_t)root((uint32_t)(re * re) + (uint32_t)(im * im));
    }
    while (lo < hi) {                                   /* the median, by halving */
        int mid = (lo + hi) / 2, n = 0;
        for (i = 0; i <= 2 * BAND; i++) n += a[i] <= mid;
        if (n > BAND) hi = mid; else lo = mid + 1;
    }
    lo = lo * 11 / 10;
    for (i = 0; i <= 2 * BAND; i++) a[i] = a[i] > lo ? a[i] - lo : 0;
    return down - up;
}

/* Pitch period and tuning of one frame. */
static void frame(void)
{
    static int32_t a[2 * BAND + 1], mag[MAGS], best[SB_PITCH];
    uint32_t t = s_n - 1, u;
    int16_t *r = s_r[t % HELD], *v = s_v[t % HELD];
    uint8_t *from = s_from[t % HELD];
    int i, k, d, sh = 0, ex = spectrum(a), top = 0;
    int32_t r0;
    float g = 1.0f;
    for (i = 0; i < 2 << LG; i++) s_f[i] = 0;
    for (i = -BAND; i <= BAND; i++) s_f[2 * (i & 4095)] = a[i + BAND];
    fft(s_f, LG, 1);                                    /* s_f[0] is the largest */
    while (s_f[0] >> sh > 32767) sh++;
    r0 = s_f[0] >> sh;
    if (r0 < 1) r0 = 1;
    for (i = 0; i < 2 * LAGS; i++) r[i] = (int16_t)(s_f[i] >> sh);
    for (i = 0; i < MAGS; i++) mag[i] = (int32_t)root((uint32_t)(r[2 * i] * r[2 * i]) + (uint32_t)(r[2 * i + 1] * r[2 * i + 1]));
    for (i = 0; i < SB_PITCH; i++) {                    /* high at the period and not half-way */
        int32_t p = k_sb_pitch[i], s = 0;
        for (k = 1; k <= 3; k++) s += mag[(k * p + 128) >> 8] - mag[((2 * k - 1) * p + 256) >> 9];
        s = s * 1365 / r0;
        v[i] = (int16_t)(s > 4096 ? 4096 : s);
    }
    for (i = 1; i < SB_PITCH; i++) if (s_best[i] > s_best[top]) top = i;
    for (i = 0; i < SB_PITCH; i++) {                    /* the pitch goes on from the last frame */
        int32_t m = s_best[top] - CAP;
        int w = top;
        for (d = -12; d <= 12; d++) {
            int32_t q;
            if (i + d < 0 || i + d >= SB_PITCH) continue;
            q = s_best[i + d] - JUMP * (d < 0 ? -d : d);
            if (q > m) { m = q; w = i + d; }
        }
        best[i] = m + v[i];
        from[i] = (uint8_t)w;
    }
    top = 0;
    for (i = 1; i < SB_PITCH; i++) if (best[i] > best[top]) top = i;
    for (i = 0; i < SB_PITCH; i++) s_best[i] = best[i] - best[top];

    for (i = ex; i > 0; i--) g *= 4.0f;
    for (i = ex; i < 0; i++) g *= 0.25f;
    for (i = 0; i < GROUPS; i++) {
        const int32_t *q = a + 4 * i;
        uint32_t s = 0;
        for (k = 0; k < 4; k++) s += (uint32_t)(q[k] * q[k]) >> 2;
        s_g[t % HELD][i] = g * (float)(int32_t)s;
    }
    if (t < LATE) return;                               /* now the frame 0.2 s ago */
    for (u = t; u > t - LATE; u--) top = s_from[u % HELD][top];
    u = t - LATE;
    d = s_v[u % HELD][top] - VMIN;
    s_w[u % FRAMES] = (int16_t)(d > 0 ? d : 0);
    {
        static int32_t sum[SB_TUNES];
        const int16_t *q = s_r[u % HELD];
        int8_t *e = s_e[u % FRAMES];
        int32_t p = k_sb_pitch[top], q0 = q[0] > 0 ? q[0] : 1;
        for (i = 0; i < SB_TUNES; i++) sum[i] = 0;
        for (k = 1; k <= COMB; k++) {
            int at = (k * p + 128) >> 8, j = 0, w = 3 * k / 2;
            int32_t m = -1, re, im;
            uint32_t ph, step;
            for (i = at - w; i <= at + w && i < LAGS; i++) {
                int32_t c = (q[2 * i] * q[2 * i] + q[2 * i + 1] * q[2 * i + 1]) >> 1;
                if (c > m) { m = c; j = i; }
            }
            if (m < 0) break;
            re = q[2 * j]; im = q[2 * j + 1];
            step = (uint32_t)j * SB_TURN;               /* 10 Hz for that long */
            ph = (uint32_t)(-SB_ZERO - 150) * step;
            for (i = 0; i < SB_TUNES; i++, ph += step) sum[i] += (re * cosine(ph) + im * sine(ph)) >> 15;
        }
        for (i = 0; i < SB_TUNES; i++) {
            int32_t c = sum[i] * 21 / q0;               /* 127 / 6 */
            e[i] = (int8_t)(c > 127 ? 127 : c < 0 ? 0 : c);
        }
    }
    {
        float *p = s_p[(u >> 3) % PARTS];
        if (!(u & 7u)) for (i = 0; i < GROUPS; i++) p[i] = 0;
        if (d > 0) for (i = 0; i < GROUPS; i++) p[i] += (float)d * s_g[u % HELD][i];
    }
}

/* The share of the sound from 180 to 2900 Hz above each tuning, as float. */
static void inside(uint32_t from, uint32_t to, float *out)
{
    static float p[GROUPS], c[GROUPS + 1], so[GROUPS];
    float top = 0, low, all;
    uint32_t t;
    int i, j;
    for (i = 0; i < GROUPS; i++) p[i] = 0;
    for (t = from >> 3; t <= to >> 3; t++) for (i = 0; i < GROUPS; i++) p[i] += s_p[t % PARTS][i];
    for (i = 0; i < GROUPS; i++) {                      /* 30% are weaker than this */
        float v = p[i];
        for (j = i; j > 0 && so[j - 1] > v; j--) so[j] = so[j - 1];
        so[j] = v;
    }
    low = so[GROUPS * 3 / 10] * 1.3f;
    top = so[GROUPS - 1] - low;
    c[0] = 0;
    for (i = 0; i < GROUPS; i++) {
        float v = p[i] - low;
        c[i + 1] = c[i] + (v > 0 && top > 0 ? (float)(int32_t)root((uint32_t)(v / top * 1.0e9f)) : 0.0f);
    }
    all = c[GROUPS] + 1.0f;
    for (i = 0; i < SB_TUNES; i++) {
        float lo = ((float)(10 * (i - SB_ZERO) + 180) + 843.75f) * (1.0f / 24.4140625f), hi = lo + 2720.0f / 24.4140625f;
        float a, b;
        lo = lo < 0 ? 0 : lo;
        hi = hi > GROUPS - 0.01f ? GROUPS - 0.01f : hi;
        j = (int)lo; a = c[j] + (c[j + 1] - c[j]) * (lo - (float)j);
        j = (int)hi; b = c[j] + (c[j + 1] - c[j]) * (hi - (float)j);
        out[i] = (b - a) / all;
    }
}

static int32_t near_by(uint32_t from, uint32_t to, int i)
{
    int32_t s = 0;
    for (; from < to; from++) s += s_w[from % FRAMES] * s_e[from % FRAMES][i] >> 6;
    return s;
}

/* Tuning for block b, from the frames between it and the newest one. */
static void decide(uint32_t b)
{
    static int32_t s[SB_TUNES];
    static float q[SB_TUNES];
    uint32_t t, from = b + 1, to = s_n - LATE;          /* frame t ends with block t */
    float most = 0, next = 0;
    int i, j = 0, sure, d;
    for (i = 0; i < SB_TUNES; i++) s[i] = 0;
    for (t = from; t < to; t++) {
        int32_t w = s_w[t % FRAMES];
        const int8_t *e = s_e[t % FRAMES];
        if (w) for (i = 0; i < SB_TUNES; i++) s[i] += w * e[i];
    }
    inside(from, to - 1, q);
    for (i = 0; i < SB_TUNES; i++) {
        q[i] = (float)s[i] * q[i] * q[i] * q[i];
        if (q[i] > most) { most = q[i]; j = i; }
    }
    if (s[j] < SB_VOICE) {                              /* no voice: stay for a minute */
        s_sure = 0;
        if (++s_quiet > 600) s_tune = SB_ZERO;
        return;
    }
    s_quiet = 0;
    for (i = 0; i < SB_TUNES; i++) if ((i < j - 6 || i > j + 6) && q[i] > next) next = q[i];
    sure = next < 0.75f * most;
    d = j > s_tune ? j - s_tune : s_tune - j;
    if (d <= 2) { if (sure) s_sure = 1; return; }
    next = 0;                                           /* does the tuning we have still fit? */
    for (i = 0; i < SB_TUNES; i++) if (i >= s_tune - 3 && i <= s_tune + 3 && q[i] > next) next = q[i];
    if (next > 0.5f * most) return;
    /* While the last station is still talking, and 0.2 s after, wait. */
    if (near_by(from - 9, from + NEAR, j) < near_by(from - 9, from + NEAR, s_tune)) return;
    s_tune = j;
    s_sure = sure;
}

/* As demod_usb() was in monitor.c: upper sideband, and the power of the lower one. */
static void demod(uint32_t b, uint32_t block)
{
    static sb_out_t o;
    static int32_t x[2 * (SB_TAPS - 1 + N12)], up[N12];
    uint32_t step = (uint32_t)(SB_ZERO - s_tune) * (SB_TURN * 2u), ph, top = 0;
    int k, j, sh = 0;
    double low = 0;
    for (k = 0; k < SB_TAPS - 1 + N12; k++) {
        int n = k - (SB_TAPS - 1);
        const int16_t *p = n < 0 ? s_iq[(b + KEPT - 1) % KEPT] + 2 * (n + N12) : s_iq[b % KEPT] + 2 * n;
        int32_t c, s;
        ph = (b * N12 + (uint32_t)n) * step;
        c = cosine(ph); s = sine(ph);
        x[2 * k] = (p[0] * c - p[1] * s) >> 15;
        x[2 * k + 1] = (p[0] * s + p[1] * c) >> 15;
    }
    for (k = 0; k < N12; k++) {
        const int32_t *RESTRICT p = x + 2 * k;
        int32_t re = 0, im = 0;
        double d;
        for (j = 0; j < SB_TAPS; j++) { re += p[2 * j] * k_sb_usb[2 * j]; im += p[2 * j + 1] * k_sb_usb[2 * j + 1]; }
        up[k] = re + im;
        top |= (uint32_t)(up[k] < 0 ? -up[k] : up[k]);
        d = (double)(re - im) * (1.0 / 16384.0);
        low += d * d;
    }
    while (top >> sh > 32767u) sh++;
    for (k = 0; k < N12 / 2; k++) o.pcm[k] = (uint32_t)((up[2 * k] >> sh) & 0xFFFF) | (uint32_t)(up[2 * k + 1] >> sh) << 16;
    low = low * 16.0 / N12;
    o.block = block;
    o.form = (uint32_t)sh << 16 | (uint32_t)s_sure << 23 | (uint32_t)s_tune << 24;
    o.power = low > 4.0e9 ? 4000000000u : (uint32_t)low;
    share_push(&g_sb_out[block % SB_OUT], &o, SHARE_WORDS(sb_out_t), 0);
}

static void reset(void)
{
    int i;
    for (i = 0; i < (int)(sizeof s_x / sizeof s_x[0]); i++) s_x[i] = 0;
    for (i = 0; i < (int)(sizeof s_y / sizeof s_y[0]); i++) s_y[i] = 0;
    for (i = 0; i < 2 * 1024; i++) s_z[i] = 0;
    for (i = 0; i < 2 * N12; i++) s_iq[KEPT - 1][i] = 0;
    for (i = 0; i < SB_PITCH; i++) s_best[i] = 0;
    for (i = 0; i < FRAMES; i++) s_w[i] = 0;
    for (i = 0; i < HELD * SB_PITCH; i++) s_v[0][i] = 0;
    s_n = 0;
    s_tune = SB_ZERO;
    s_sure = s_quiet = 0;
}

void sb_init(void)
{
    int i;
    for (i = 0; i < RX_IN; i++) g_sb_in[i].seq = 0;
    s_stat.blocks = s_stat.lost = s_stat.busy = s_stat.tune = 0;
    s_next = s_block = 0;
    reset();
    share_push(&g_sb_stat, &s_stat, SHARE_WORDS(sb_stat_t), 0);
}

static void block(const uint32_t *b)
{
    int32_t *x = s_x + 2 * (SB_TAPS1 - 2), *y = s_y + 2 * (SB_TAPS2 - 2);
    int16_t *q;
    int i, k;
    if (b[1] != s_block + 1) reset();                   /* a new start, or something lost */
    s_block = b[1];
    q = s_iq[s_n % KEPT];
    for (i = 0; i < RX_BLK; i++) {
        x[2 * i] = (int16_t)(b[3 + i] & 0xFFFFu);
        x[2 * i + 1] = (int16_t)(b[3 + i] >> 16);
    }
    if (b[2] == 1u) for (i = 0; i < RX_BLK; i++) {      /* 5 kHz down: a fifth of a turn each, 128 turns a block */
        static const int16_t co[5] = { 32767, 10126, -26510, -26510, 10126 }, si[5] = { 0, -31164, -19261, 19261, 31164 };
        int32_t re = x[2 * i], im = x[2 * i + 1], c = co[i % 5], s = si[i % 5];
        x[2 * i] = ((re * c >> 1) - (im * s >> 1) + 8192) >> 14;
        x[2 * i + 1] = ((re * s >> 1) + (im * c >> 1) + 8192) >> 14;
    }
    for (i = 0; i < N12; i++) {                         /* 4 times as large: weak signals are a few steps */
        const int32_t *RESTRICT p = s_x + 4 * i;
        uint32_t ph = (s_n * N12 + (uint32_t)i) * (0u - SB_TURN * 300u), n;
        int32_t re = 4096, im = 4096, c = cosine(ph), s = sine(ph);
        for (k = 0; k < SB_TAPS1; k++) { re += p[2 * k] * k_sb_half[k]; im += p[2 * k + 1] * k_sb_half[k]; }
        re >>= 13; im >>= 13;
        q[2 * i] = (int16_t)(re = re > 32767 ? 32767 : re < -32768 ? -32768 : re);
        q[2 * i + 1] = (int16_t)(im = im > 32767 ? 32767 : im < -32768 ? -32768 : im);
        y[2 * i] = (re * (c >> 1) - im * (s >> 1)) >> 14;       /* 1500 Hz to the middle */
        y[2 * i + 1] = (re * (s >> 1) + im * (c >> 1)) >> 14;
        if (!(i & 1)) continue;
        p = s_y + 2 * (i - 1);
        re = im = 16384;
        for (k = 0; k < SB_TAPS2; k++) { re += (p[2 * k] >> 1) * k_sb_quarter[k]; im += (p[2 * k + 1] >> 1) * k_sb_quarter[k]; }
        n = (s_n * N6 + (uint32_t)i / 2) & 1023;
        s_z[2 * n] = (int16_t)(re >> 15);
        s_z[2 * n + 1] = (int16_t)(im >> 15);
    }
    for (i = 0; i < 2 * (SB_TAPS1 - 2); i++) s_x[i] = s_x[2 * RX_BLK + i];
    for (i = 0; i < 2 * (SB_TAPS2 - 2); i++) s_y[i] = s_y[2 * N12 + i];
    s_n++;
    if (s_n * N6 >= WIN) frame();
    if (s_n > SB_LOOK) {
        uint32_t t = s_n - 1 - SB_LOOK;
        if (!(t & 3u)) decide(t);
        demod(t, s_block - SB_LOOK);
        s_stat.tune = (uint32_t)s_tune;
    }
}

int sb_poll(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_sb_in[(s_next + 1) % RX_IN];
    uint32_t t = cycles_now(), seq = slot[0];
    int i;
    if (!seq || (int32_t)(seq - (s_next + 1)) < 0) return 0;
    for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, SHARE_WORDS(rx_block_t))) return 0;        /* still being written */
    s_stat.lost += b[0] - (s_next + 1);
    s_next = b[0];
    block(b);
    s_stat.blocks = s_next;
    s_stat.busy += (cycles_now() - t) >> 10;
    share_push(&g_sb_stat, &s_stat, SHARE_WORDS(sb_stat_t), 0);
    return 1;
}
