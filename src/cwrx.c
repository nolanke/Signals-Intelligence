/* CW receiver for core 3. Watches 4 kHz around 144.050 MHz, finds keyed carriers
   and decodes up to four at once with cw.c. In: that step of the filter bank at
   25 kS/s. A signal is found a little after it starts, so 5 s are kept and the
   decoder starts just before the first dot. Portable C89. */
#include <math.h>
#include "cw.h"
#include "cw_tables.h"
#include "platform.h"
#include "rxlink.h"
#include "share.h"
#include "tables.h"

#define RATE   6250
#define RING   32768                    /* samples at 6250 S/s: 5.2 s */
#define BACK   28000                    /* how far a decoder may start back */
#define BLK    25                       /* 4 ms, as cw.c expects */
#define HOP    (CW_FFT / 2)
#define EDGE   328                      /* 2 kHz in steps of 6.1 Hz */
#define NRX    4
#define FOUND  12.0f                    /* times the noise, in 3 steps: 0 dB in 500 Hz */
#define CLOSE  16                       /* steps: 100 Hz */
#define SILENT 625                      /* blocks: 2.5 s, the end of a transmission */
#define KEYED  500                      /* blocks: longer is a carrier, not CW */
#define CHARS  (4 * CR_TEXT)
#ifndef _TMS320C6X
rx_block_t g_cr_in[RX_IN];
#endif

enum { FREE, RUN, HOLD };
typedef struct {
    int state, bin, idx, quiet, on;
    uint32_t at, begin, end;            /* samples: next, start of text, end of the last one */
    uint32_t ph, step;
    int32_t ci[3], cq[3];
    float lo, top;                      /* levels of the noise and the key down */
    cw_t cw;
    char text[CHARS];
} rx_t;

static int32_t r_x[2 * (CR_TAPS - 1 + RX_BLK)];
static int32_t r_y[2 * RING];
static float r_noise;                   /* usual power of one step */
static float r_avg[2 * EDGE + 3];       /* power of each step, from -EDGE - 1 */
static rx_t r_rx[NRX];
static uint32_t r_n, r_block, r_seen, r_next;
static int r_frames;
static cr_stat_t r_stat;

static void reset(void)
{
    int i;
    for (i = 0; i < 2 * (CR_TAPS - 1); i++) r_x[i] = 0;
    for (i = 0; i < NRX; i++) { r_rx[i].state = FREE; r_rx[i].bin = 9999; r_rx[i].end = 0; }
    r_n = r_seen = 0;
    r_frames = 0;
}

void cr_init(void)
{
    int i;
    for (i = 0; i < RX_IN; i++) g_cr_in[i].seq = 0;
    r_stat.blocks = r_stat.lost = r_stat.busy = r_stat.messages = r_stat.carriers = 0;
    r_next = r_block = 0;
    reset();
    share_push(&g_cr_stat, &r_stat, SHARE_WORDS(cr_stat_t), 0);
}

/* more: a part of a long transmission, the rest follows with the same frequency. */
static void report(rx_t *r, int more)
{
    static cr_msg_t o;
    int32_t dot = (r->cw.lg - r->cw.sh) / 2;            /* 4 ms blocks x 16 */
    float s = r->top / (r->lo * 1.128f + 1.0f);
    uint32_t i;
    while (r->cw.nout && r->text[r->cw.nout - 1] == ' ') r->cw.nout--;
    if (r->cw.nout || !more) {
        for (i = r->cw.nout; i < CHARS; i++) r->text[i] = 0;
        o.seq = ++r_stat.messages;
        o.block = r_block - (r_n - r->begin) / (RX_BLK / 4);
        o.hz = (int32_t)floor(r->bin * (double)RATE / CW_FFT + 0.5);
        /* A level covers 12 ms, so 83 Hz: 7.8 dB less noise than 500 Hz. */
        o.snr = (int32_t)floor(20.0 * log10(s > 0.01f ? s : 0.01f) - 7.8 + 0.5);
        o.wpm = dot > 0 ? (uint32_t)((4800 + dot / 2) / dot) : 0;
        o.ms = (r->at - r->begin) * 4u / BLK;
        o.more = (uint32_t)more;
        for (i = 0; i < CR_TEXT; i++) {
            const uint8_t *t = (const uint8_t *)r->text + 4 * i;
            o.text[i] = t[0] | (uint32_t)t[1] << 8 | (uint32_t)t[2] << 16 | (uint32_t)t[3] << 24;
        }
        share_push(&g_cr_out[(o.seq - 1) % CR_OUT], &o, SHARE_WORDS(cr_msg_t), 0);
    }
    r->cw.nout = 0;
    r->begin = r->at;
}

/* Strength of the signal over the last 12 ms, for the next 4 ms block. */
static int32_t level(rx_t *r)
{
    int32_t i, q, ai, aq, a = 0, b = 0;
    int k;
    for (k = 0; k < BLK; k++) {
        const int32_t *y = r_y + 2 * ((r->at + (uint32_t)k) % RING);
        int32_t c = k_cw_sin[((r->ph >> 24) + 64) & 255], s = k_cw_sin[r->ph >> 24];
        a += (int32_t)(((int64_t)y[0] * c + (int64_t)y[1] * s) >> 15);
        b += (int32_t)(((int64_t)y[1] * c - (int64_t)y[0] * s) >> 15);
        r->ph += r->step;
    }
    r->at += BLK;
    r->ci[r->idx] = a;
    r->cq[r->idx] = b;
    if (++r->idx == 3) r->idx = 0;
    i = r->ci[0] + r->ci[1] + r->ci[2];
    q = r->cq[0] + r->cq[1] + r->cq[2];
    ai = i < 0 ? -i : i;
    aq = q < 0 ? -q : q;
    return ai > aq ? ai + (aq >> 2) + (aq >> 3) : aq + (ai >> 2) + (ai >> 3);
}

static void tune(rx_t *r, uint32_t at)
{
    int i;
    for (i = 0; i < 3; i++) r->ci[i] = r->cq[i] = 0;
    r->at = at;
    r->ph = 0;
    r->idx = 0;
}

/* A signal at step b: look back for its first dot and start a decoder there. */
static void start(rx_t *r, int b)
{
    static int32_t lv[BACK / BLK], so[BACK / BLK];
    const float *a = r_avg + b + EDGE + 1;
    float d = a[-1] - 2 * a[0] + a[1], f = (float)b;
    uint32_t back = r_n < BACK ? r_n : BACK, first;
    int i, j, k, n, run = 0;
    if (d < 0) f += 0.5f * (a[-1] - a[1]) / d;
    for (i = 0; i < NRX; i++) {                         /* not what has been decoded already */
        int w = r_rx[i].bin - b;
        if (r_rx[i].state == FREE && w < CLOSE && w > -CLOSE && r_n - r_rx[i].end < back) back = r_n - r_rx[i].end;
    }
    n = (int)(back / BLK);
    if (n < 100) return;
    r->bin = b;
    r->step = (uint32_t)(int32_t)(f * (4294967296.0 / CW_FFT));
    first = r_n - (uint32_t)n * BLK;
    tune(r, first);
    for (i = 0; i < n; i++) lv[i] = level(r);
    for (i = 2; i < n; i++) so[i - 2] = lv[i];
    n -= 2;
    for (k = n / 2; k; k /= 2) {
        for (i = k; i < n; i++) {
            int32_t v = so[i];
            for (j = i; j >= k && so[j - k] > v; j -= k) so[j] = so[j - k];
            so[j] = v;
        }
    }
    r->lo = 1.876f * so[n / 5];                         /* the mean of noise, from its lowest fifth */
    r->top = (float)so[n - 1 - n / 40];
    if (r->top < 3.0f * r->lo) return;                  /* noise reaches 2.2; later, when more has been heard */
    for (i = 2; i < n + 2 && run < 4; i++) run = lv[i] > 0.5f * (r->lo + r->top) ? run + 1 : 0;
    i -= 4 + 75;                                        /* 0.3 s of noise first */
    if (i < 0) i = 0;
    tune(r, first + (uint32_t)i * BLK);
    cw_init(&r->cw, 0, r->text, CHARS);
    r->begin = r->at;
    r->quiet = r->on = 0;
    r->state = RUN;
}

/* Free again. What is left of it in the average must not start the next one. */
static void done(rx_t *r)
{
    int i;
    r->end = r->at;
    r->state = FREE;
    for (i = r->bin - CLOSE; i <= r->bin + CLOSE; i++) if (i >= -EDGE - 1 && i <= EDGE + 1) r_avg[i + EDGE + 1] = r_noise;
}

/* Is this only the edge of a stronger signal, on air now within 200 Hz? */
static int shadow(const rx_t *r)
{
    int i, w;
    for (i = 0; i < NRX; i++) {
        w = r_rx[i].bin - r->bin;
        if (&r_rx[i] != r && r_rx[i].state == RUN && r_rx[i].quiet < 50 && w > -33 && w < 33 && r_rx[i].top > 2.0f * r->top) return 1;
    }
    return 0;
}

static void run(rx_t *r)
{
    if (r->state == RUN && r->quiet < 50 && shadow(r)) { r->cw.nout = 0; done(r); return; }
    while (r->state == RUN && r_n - r->at >= BLK) {
        int32_t v = level(r), dot = r->cw.locked ? (r->cw.lg - r->cw.sh) / 32 : 25;
        if (r->at - r->begin < 3 * BLK && !r->cw.started) continue;     /* the first two are not full */
        if (v > 0.65f * r->lo + 0.35f * r->top) {
            r->quiet = 0;
            r->on++;
            if (v > 0.5f * (r->lo + r->top)) r->top += (v - r->top) / 64.0f;
        } else {
            r->on = 0;
            r->quiet++;
            if (r->quiet > 6) r->lo += (v - r->lo) / 256.0f;
        }
        /* Past a word space the decoder would lower its threshold into the noise. */
        if (r->quiet <= 10 * dot || r->cw.started < 8) cw_decode(&r->cw, &v, 1);
        if (r->on > KEYED) {
            report(r, 0);
            r->state = HOLD;
            r_stat.carriers++;
        } else if (r->quiet > SILENT) {
            cw_finish(&r->cw);
            report(r, 0);
            done(r);
        } else if ((r->cw.nout > 90 && r->text[r->cw.nout - 1] == ' ') || r->cw.nout > CHARS - 4) report(r, 1);
    }
}

/* Every 82 ms: spectrum of the last 164 ms, averaged over 1.3 s; look for a signal. */
static void search(void)
{
    static int16_t x[2 * CW_FFT];
    static float so[2 * EDGE + 1];
    uint32_t at = r_n - CW_FFT;
    int32_t top = 1;
    int i, j, k, sh = 0, best = 0, n = 2 * EDGE + 1;
    float g, noise, most = 0;
    for (i = 0; i < 2 * CW_FFT; i++) {
        int32_t v = r_y[(2 * at + (uint32_t)i) % (2 * RING)];
        top |= v < 0 ? -v : v;
    }
    while (top >> sh > 16383) sh++;
    for (i = 0; i < CW_FFT; i++) {
        int32_t c = i < CW_FFT / 2 ? k_twiddle[2 * i] : i == CW_FFT / 2 ? -32768 : k_twiddle[2 * (CW_FFT - i)];
        int32_t w = (32768 - c) >> 1;                   /* Hann, Q15 */
        const int32_t *y = r_y + 2 * ((at + (uint32_t)i) % RING);
        x[2 * i] = (int16_t)(((int64_t)y[0] * w) >> (15 + sh));
        x[2 * i + 1] = (int16_t)(((int64_t)y[1] * w) >> (15 + sh));
    }
    fft_q15(x, k_twiddle, CW_FFT, CW_FFT_LOG2);
    g = (float)(1 << sh) * (float)(1 << sh);
    for (i = 0; i < 2 * EDGE + 3; i++) {
        const int16_t *p = x + 2 * ((i - EDGE - 1) & (CW_FFT - 1));
        float v = g * (float)((int32_t)p[0] * p[0] + (int32_t)p[1] * p[1]);
        r_avg[i] = r_frames ? r_avg[i] + (v - r_avg[i]) / 16.0f : v;
    }
    if (++r_frames < 6) return;
    for (i = 0; i < n; i++) so[i] = r_avg[i + 1];
    for (k = n / 2; k; k /= 2) {
        for (i = k; i < n; i++) {
            float v = so[i];
            for (j = i; j >= k && so[j - k] > v; j -= k) so[j] = so[j - k];
            so[j] = v;
        }
    }
    r_noise = so[n / 2];
    noise = 3.0f * so[n / 2] + 0.1f * g;                /* 0.1 g: rounding in the FFT */
#define P3(b) (r_avg[(b) + EDGE] + r_avg[(b) + EDGE + 1] + r_avg[(b) + EDGE + 2])
    for (i = 0; i < NRX; i++) {
        if (r_rx[i].state == HOLD && P3(r_rx[i].bin) < 0.5f * FOUND * noise) { r_rx[i].state = FREE; r_rx[i].end = r_n; }
    }
    for (i = -EDGE; i <= EDGE; i++) {
        float p = P3(i);
        if (p < FOUND * noise || p <= most) continue;
        for (j = 0; j < NRX; j++) if (r_rx[j].state != FREE && i - r_rx[j].bin < CLOSE && r_rx[j].bin - i < CLOSE) break;
        if (j < NRX) continue;
        /* Key clicks and the edges of something stronger are not signals. */
        for (k = -60; k <= 60; k++) if (i + k >= -EDGE && i + k <= EDGE && P3(i + k) > (k < 4 && k > -4 ? 1.0f : 50.0f) * p) break;
        if (k <= 60) continue;
        most = p;
        best = i;
    }
    if (most > 0) for (j = 0; j < NRX; j++) if (r_rx[j].state == FREE) { start(&r_rx[j], best); break; }
}

static void block(const uint32_t *b)
{
    int32_t *x = r_x + 2 * (CR_TAPS - 1);
    int i, k;
    if (b[1] != r_block + 1) reset();                   /* a new start, or something lost */
    r_block = b[1];
    for (i = 0; i < RX_BLK; i++) {
        x[2 * i] = (int16_t)(b[3 + i] & 0xFFFFu);
        x[2 * i + 1] = (int16_t)(b[3 + i] >> 16);
    }
    for (i = 3; i < RX_BLK; i += 4) {                   /* gain of 64 in all: no loss for weak signals */
        const int32_t *p = r_x + 2 * i;
        int32_t *y = r_y + 2 * (r_n % RING);
        int64_t re = 0, im = 0;
        for (k = 0; k < CR_TAPS; k++) { re += (int64_t)p[2 * k] * k_cr_fir[k]; im += (int64_t)p[2 * k + 1] * k_cr_fir[k]; }
        y[0] = (int32_t)(re >> 9);
        y[1] = (int32_t)(im >> 9);
        r_n++;
    }
    for (i = 0; i < 2 * (CR_TAPS - 1); i++) r_x[i] = r_x[2 * RX_BLK + i];
    for (i = 0; i < NRX; i++) run(&r_rx[i]);
    while (r_n - r_seen >= CW_FFT) { search(); r_seen += HOP; }
}

int cr_poll(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_cr_in[(r_next + 1) % RX_IN];
    uint32_t t = cycles_now(), seq = slot[0];
    int i;
    if (!seq || (int32_t)(seq - (r_next + 1)) < 0) return 0;
    for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, SHARE_WORDS(rx_block_t))) return 0;        /* still being written */
    r_stat.lost += b[0] - (r_next + 1);
    r_next = b[0];
    block(b);
    r_stat.blocks = r_next;
    r_stat.busy += (cycles_now() - t) >> 10;
    share_push(&g_cr_stat, &r_stat, SHARE_WORDS(cr_stat_t), 0);
    return 1;
}
