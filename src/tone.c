/* CTCSS: finds the steady low tone (67 to 254.1 Hz) under the voice on the FM channels, on
   core 3 beside CW. In: the audio of every open channel, 12.5 kS/s, from core 0. It is taken
   down to 1250 S/s; every half second the last 1.024 s are compared with the 50 standard tones.
   A tone counts when two such looks in a row agree, so 1.6 s of a transmission are needed. The same audio
   goes to digital.c, which says whether it is digital voice, and to calls.c: DTMF, 1750 Hz and DCS. Portable C89. */
#include <math.h>
#include "calls.h"
#include "digital.h"
#include "kernels.h"
#include "platform.h"
#include "rxlink.h"
#include "share.h"

#define TONES 50
#define NRX   10                        /* transmissions at once */
#define DOWN  10
#define TAPS  80
#define LOOK  1280                      /* samples at 1250 S/s: 1.024 s */
#define HALF  (LOOK / 2)
#define ROOM  (LOOK + 128)              /* a look may come late, when no more blocks wait */
#define GAP   3                         /* blocks that may be lost */
#define FLOOR 100.0f                    /* Hz of deviation; 500 to 800 is usual, half in narrow FM */
#define CLEAR 4.0f                      /* times the other tones */
#define PI    3.14159265358979
#ifndef _TMS320C6X
tn_block_t g_tn_in[TN_IN];
#endif

/* 1/10 Hz: the 50 tones of TIA-603 and common radios. */
static const uint16_t k_tone[TONES] = {
    670, 693, 719, 744, 770, 797, 825, 854, 885, 915, 948, 974, 1000, 1035, 1072, 1109, 1148, 1188, 1230, 1273,
    1318, 1365, 1413, 1462, 1514, 1567, 1598, 1622, 1655, 1679, 1713, 1738, 1773, 1799, 1835, 1862, 1899, 1928,
    1966, 1995, 2035, 2065, 2107, 2181, 2257, 2291, 2336, 2418, 2503, 2541
};
typedef struct {
    uint32_t ch, next;                  /* the block expected */
    int n, last, told;                  /* samples; tone of the look before and the one reported, or -1 */
    int16_t old[TAPS - DOWN];
    int16_t x[ROOM];
    int dcs, dcs_told;                  /* the same for DCS */
    dv_rx_t dv;
    dt_rx_t dt;
} tn_rx_t;
static tn_rx_t t_rx[NRX];
static int16_t t_fir[TAPS], t_hann[LOOK], t_sin[1024];
static uint32_t t_next;
static tn_stat_t t_stat;

void tn_init(void)
{
    double h[TAPS], sum = 0;
    int i;
    for (i = 0; i < TN_IN; i++) g_tn_in[i].seq = 0;
    for (i = 0; i < NRX; i++) t_rx[i].ch = 0xFFFFu;
    for (i = 0; i < 1024; i++) t_sin[i] = (int16_t)floor(16384.0 * sin(2 * PI * i / 1024) + 0.5);
    for (i = 0; i < LOOK; i++) t_hann[i] = (int16_t)floor(16384.0 * (1 - cos(2 * PI * (i + 0.5) / LOOK)) - 0.5);
    /* Level to 260 Hz, 60 dB down from 990 Hz, which 1250 S/s would fold onto the tones. */
    for (i = 0; i < TAPS; i++) {
        double t = i - (TAPS - 1) / 2.0, w = 2 * PI * (i + 0.5) / TAPS;
        h[i] = sin(2 * PI * 600.0 / 12500.0 * t) / t * (0.42 - 0.5 * cos(w) + 0.08 * cos(2 * w));
        sum += h[i];
    }
    for (i = 0; i < TAPS; i++) t_fir[i] = (int16_t)floor(32768.0 * h[i] / sum + 0.5);
    dv_setup();
    calls_setup();
    t_next = 0;
    t_stat.blocks = t_stat.lost = t_stat.busy = t_stat.messages = 0;
    share_push(&g_tn_stat, &t_stat, SHARE_WORDS(tn_stat_t), 0);
}

/* Sum of x[k] * window * e^-jwt over n samples; ph goes on. */
static void line(const int16_t *RESTRICT x, int n, int stride, uint32_t *ph, uint32_t step, int32_t *re, int32_t *im)
{
    int32_t a = 0, b = 0;
    uint32_t p = *ph;
    int k;
    for (k = 0; k < n; k++) {
        int32_t v = (x[k] * t_hann[k * stride]) >> 15;
        a += (v * t_sin[((p >> 22) + 256) & 1023]) >> 10;
        b -= (v * t_sin[p >> 22]) >> 10;
        p += step;
    }
    *ph = p;
    *re = a;
    *im = b;
}

/* The tone in the last LOOK samples, or -1. cHz: measured, 1/100 Hz; dev: Hz. */
static int look(const int16_t *x, uint32_t *chz, uint32_t *dev)
{
    float p[TONES], rest = 0, amp, r, i, a1, a2, e;
    int32_t re, im, r1, i1, r2, i2;
    uint32_t ph, step;
    int k, best = 0, n = 0;
    for (k = 0; k < TONES; k++) {
        ph = 0;
        line(x, LOOK, 1, &ph, (uint32_t)(k_tone[k] * (4294967296.0 / 12500.0)), &re, &im);
        p[k] = (float)re * re + (float)im * im;
        if (p[k] > p[best]) best = k;
    }
    for (k = 0; k < TONES; k++) {
        int d = (int)k_tone[k] - (int)k_tone[best];
        if (d < 60 && d > -60) continue;
        rest += p[k];
        n++;
    }
    amp = (float)sqrt(p[best]) * (25000.0f / 131072.0f / 5120.0f);
    if (amp < FLOOR || p[best] * n < CLEAR * CLEAR * rest) return -1;
    /* Steady? Both halves alike, and from the turn between them the exact frequency. */
    ph = 0;
    step = (uint32_t)(k_tone[best] * (4294967296.0 / 12500.0));
    line(x, HALF, 2, &ph, step, &r1, &i1);
    line(x + HALF, HALF, 2, &ph, step, &r2, &i2);
    a1 = (float)r1 * r1 + (float)i1 * i1;
    a2 = (float)r2 * r2 + (float)i2 * i2;
    if (a1 > 2.5f * a2 || a2 > 2.5f * a1) return -1;
    r = (float)r1 * r2 + (float)i1 * i2;
    i = (float)r1 * i2 - (float)i1 * r2;
    e = (float)(atan2(i, r) / (2 * PI * HALF / 1250.0));
    /* A whole turn more or less is 1.95 Hz: the strongest of the three is right. */
    for (a1 = 0, r = e, k = -1; k <= 1; k++) {
        i = e + k * (1250.0f / HALF);
        ph = 0;
        line(x, LOOK, 1, &ph, (uint32_t)((k_tone[best] * 0.1 + i) * (4294967296.0 / 1250.0)), &re, &im);
        a2 = (float)re * re + (float)im * im;
        if (a2 > a1) { a1 = a2; r = i; }
    }
    e = r;
    if (e < 0 ? -e > 0.3f + 0.0005f * k_tone[best] : e > 0.3f + 0.0005f * k_tone[best]) return -1;      /* mains hum: 150 Hz is not 151.4 */
    *chz = (uint32_t)(k_tone[best] * 10.0f + e * 100.0f + 0.5f);
    *dev = (uint32_t)(amp + 0.5f);
    return best;
}

static void tell(tn_rx_t *r, tn_msg_t *o, uint32_t what)
{
    o->seq = ++t_stat.messages;
    o->block = r->next - 1;
    o->ch = r->ch;
    o->tone = what;
    share_push(&g_tn_out[(o->seq - 1) % TN_OUT], o, SHARE_WORDS(tn_msg_t), 0);
}

static void judge(tn_rx_t *r)
{
    static tn_msg_t o;
    int k = look(r->x, &o.chz, &o.dev);
    if (k >= 0 && k == r->last && k != r->told) {
        r->told = k;
        tell(r, &o, k_tone[k]);
    }
    r->last = k;
    k = dcs_look(r->x, &o.dev);
    o.chz = 0;
    if (k >= 0 && k == r->dcs && k != r->dcs_told) {
        r->dcs_told = k;
        tell(r, &o, (uint32_t)(TN_DCS + k));
    }
    r->dcs = k;
    r->n -= HALF;
    for (k = 0; k < r->n; k++) r->x[k] = r->x[k + HALF];
}

static tn_rx_t *find(uint32_t ch, uint32_t block)
{
    tn_rx_t *r = t_rx;
    int i;
    for (i = 0; i < NRX && t_rx[i].ch != ch; i++) if (t_rx[i].ch == 0xFFFFu || (r->ch != 0xFFFFu && block - t_rx[i].next > block - r->next)) r = &t_rx[i];
    if (i < NRX) r = &t_rx[i];
    if (r->ch != ch || block - r->next > GAP) {         /* a new transmission */
        r->ch = ch;
        r->next = block;
        r->n = 0;
        r->last = r->told = r->dcs = r->dcs_told = -1;
        for (i = 0; i < TAPS - DOWN; i++) r->old[i] = 0;
        dv_start(&r->dv);
        dt_start(&r->dt);
    }
    return r;
}

static void take(tn_rx_t *r, const int16_t *pcm)
{
    static int16_t all[TAPS - DOWN + TN_PCM];
    static tn_msg_t o;
    int k, j, two[2];
    if (r->n + TN_PCM / DOWN > ROOM) judge(r);
    for (k = 0; k < TAPS - DOWN; k++) all[k] = r->old[k];
    for (k = 0; k < TN_PCM; k++) all[TAPS - DOWN + k] = pcm[k];
    for (k = 0; k < TN_PCM; k += DOWN) {
        int32_t a = 1 << 14;
        for (j = 0; j < TAPS; j++) a += all[k + j] * t_fir[j];
        a >>= 15;
        r->x[r->n++] = (int16_t)(a > 32767 ? 32767 : a < -32768 ? -32768 : a);
    }
    for (k = 0; k < TAPS - DOWN; k++) r->old[k] = all[TN_PCM + k];
    r->next++;
    k = dv_take(&r->dv, pcm, &o.dev);
    o.chz = 0;
    if (k != DV_NONE) tell(r, &o, (uint32_t)k);
    o.dev = 0;
    j = dt_take(&r->dt, pcm, two);
    for (k = 0; k < j; k++) tell(r, &o, (uint32_t)(two[k] == DT_BURST ? TN_BURST : TN_DTMF + two[k]));
}

int tn_poll(void)
{
    static const int16_t k_none[TN_PCM] = { 0 };
    static uint32_t b[SHARE_WORDS(tn_block_t) + 1];
    static int16_t pcm[TN_PCM];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_tn_in[(t_next + 1) % TN_IN];
    uint32_t t = cycles_now(), seq = slot[2];
    tn_rx_t *r;
    int i;
    if ((int32_t)(seq - (t_next + 1)) < 0 || seq == 0) {
        for (i = 0; i < NRX; i++) if (t_rx[i].ch != 0xFFFFu && t_rx[i].n >= LOOK) break;
        if (i == NRX) return 0;
        judge(&t_rx[i]);
    } else {
        for (i = 0; i <= SHARE_WORDS(tn_block_t); i++) b[i] = slot[i];
        if (!share_ok(b, SHARE_WORDS(tn_block_t))) return 0;            /* still being written */
        t_stat.lost += b[2] - (t_next + 1);
        t_next = b[2];
        t_stat.blocks++;
        r = find(b[0] & 255u, b[1]);
        while (r->next != b[1]) take(r, k_none);
        for (i = 0; i < TN_PCM; i++) pcm[i] = (int16_t)(b[3 + i / 2] >> (16 * (i & 1)) & 0xFFFFu);
        take(r, b[0] & 256u ? pcm : k_none);                            /* no signal: only noise */
    }
    t_stat.busy += (cycles_now() - t) >> 10;
    share_push(&g_tn_stat, &t_stat, SHARE_WORDS(tn_stat_t), 0);
    return 1;
}
