/* See aprs.h. Tables and rates are in aprs_tables.h, made by build.py. */
#include "aprs.h"
#include "aprs_tables.h"

void aprs_init(aprs_t *s, aprs_frame_t *frames)
{
    unsigned char *p = (unsigned char *)s;
    unsigned i;
    for (i = 0; i < sizeof *s; i++) p[i] = 0;
    s->frames = frames;
    s->step_m = APRS_STEP_MARK;
    s->step_s = APRS_STEP_SPACE;
    s->step_b = APRS_STEP_BIT;
    s->win = APRS_WIN;
}

void aprs_rate_12500(aprs_t *s)
{
    s->step_m = s->step_b = APRS_12K5_1200;
    s->step_s = APRS_12K5_2200;
    s->win = 10;
}

void aprs_fir_decim(const int16_t *RESTRICT x, int16_t *RESTRICT y, int n, int gain)
{
    int k, j, sh = 15 - gain;
    int32_t rnd = sh > 0 ? (int32_t)1 << (sh - 1) : 0;
    for (k = 0; k < n / APRS_DECIM; k++) {
        const int16_t *p = x + 2 * APRS_DECIM * k;
        int32_t ai = rnd, aq = rnd;
        for (j = 0; j < APRS_TAPS; j++) {
            ai += p[2 * j] * k_lpf[j];
            aq += p[2 * j + 1] * k_lpf[j];
        }
        ai >>= sh;
        aq >>= sh;
        y[2 * k]     = (int16_t)(ai > 32767 ? 32767 : ai < -32768 ? -32768 : ai);
        y[2 * k + 1] = (int16_t)(aq > 32767 ? 32767 : aq < -32768 ? -32768 : aq);
    }
}

/* Angle of (x, y) in 1/65536 turns. Octant reduction, then
   atan(r) = r * pi/4 + 0.273 * r * (1 - r), error under 0.004 rad. */
int32_t aprs_atan2(int32_t y, int32_t x)
{
    uint32_t ax = (uint32_t)(x < 0 ? -x : x), ay = (uint32_t)(y < 0 ? -y : y), r;
    int32_t a;
    if ((ax | ay) == 0) return 0;
    while ((ax | ay) > 0xFFFFu) { ax >>= 1; ay >>= 1; }
    if (ay <= ax) {
        r = (ay << 15) / ax;
        a = (int32_t)((8192u * r) >> 15) + (int32_t)((2847u * ((r * (32768u - r)) >> 15)) >> 15);
    } else {
        r = (ax << 15) / ay;
        a = 16384 - ((int32_t)((8192u * r) >> 15) + (int32_t)((2847u * ((r * (32768u - r)) >> 15)) >> 15));
    }
    if (x < 0) a = 32768 - a;
    if (y < 0) a = -a;
    return a;
}

void aprs_fm_disc(aprs_t *s, const int16_t *RESTRICT x, int16_t *RESTRICT a, int n)
{
    int k;
    int32_t pi = s->pi, pq = s->pq;
    for (k = 0; k < n; k++) {
        int32_t i = x[2 * k], q = x[2 * k + 1];
        int32_t re = i * pi + q * pq, im = q * pi - i * pq;
        int32_t v = aprs_atan2(im, re);
        a[k] = (int16_t)(v > 32767 ? 32767 : v);
        pi = i;
        pq = q;
    }
    s->pi = pi;
    s->pq = pq;
}

void aprs_afsk(aprs_t *s, const int16_t *RESTRICT a, int32_t *RESTRICT d, int n)
{
    int k, j, w = s->widx, win = s->win, tm = s->twist < 0 ? -s->twist : 0, ts = s->twist > 0 ? s->twist : 0;
    uint32_t step_m = s->step_m, step_s = s->step_s;
    uint32_t pm = s->ph_m, ps = s->ph_s;
    for (k = 0; k < n; k++) {
        int32_t v = a[k], p[4], e_m, e_s, t;
        p[0] = (v * k_sin[((pm >> 24) + 64) & 255]) >> 17;
        p[1] = (v * k_sin[pm >> 24]) >> 17;
        p[2] = (v * k_sin[((ps >> 24) + 64) & 255]) >> 17;
        p[3] = (v * k_sin[ps >> 24]) >> 17;
        pm += step_m;
        ps += step_s;
        for (j = 0; j < 4; j++) {
            s->sum[j] += p[j] - s->ring[w][j];
            s->ring[w][j] = p[j];
        }
        if (++w == win) w = 0;
        t = s->sum[0] >> 3; e_m = t * t;
        t = s->sum[1] >> 3; e_m += t * t;
        t = s->sum[2] >> 3; e_s = t * t;
        t = s->sum[3] >> 3; e_s += t * t;
        d[k] = (e_m >> tm) - (e_s >> ts);
    }
    s->widx = w;
    s->ph_m = pm;
    s->ph_s = ps;
}

uint32_t aprs_crc16(const uint8_t *p, uint32_t n)
{
    uint32_t crc = 0xFFFFu, i;
    int b;
    for (i = 0; i < n; i++) {
        crc ^= p[i];
        for (b = 0; b < 8; b++) crc = (crc & 1u) ? (crc >> 1) ^ 0x8408u : crc >> 1;
    }
    return crc;                        /* 0xF0B8 over data plus FCS = good */
}

static void frame_end(aprs_t *s)
{
    uint32_t len, i;
    if (s->nbits < 7 || (s->nbits - 7) % 8 != 0) return;   /* 7 = rest of the flag */
    len = (s->nbits - 7) / 8;
    if (len < 17) return;
    if (aprs_crc16(s->buf, len) != 0xF0B8u) { s->crc_errors++; return; }
    if (s->nframes < APRS_MAXFRAMES) {
        aprs_frame_t *f = &s->frames[s->nframes];
        f->at = s->audio_index;
        f->len = len - 2;
        for (i = 0; i < len - 2; i++) f->data[i] = s->buf[i];
    }
    s->nframes++;
}

static void hdlc_bit(aprs_t *s, int b)
{
    if (b) {
        if (++s->ones >= 7) { s->nbits = 0; s->cur = 0; return; }  /* abort */
    } else {
        int ones = s->ones;
        s->ones = 0;
        if (ones == 6) { frame_end(s); s->nbits = 0; s->cur = 0; return; }  /* flag */
        if (ones == 5) return;                                  /* stuffed 0 */
    }
    if (s->nbits >= 8u * APRS_MAXLEN) return;                   /* too long */
    s->cur |= (uint8_t)(b << (s->nbits & 7u));
    if ((s->nbits & 7u) == 7u) { s->buf[s->nbits >> 3] = s->cur; s->cur = 0; }
    s->nbits++;
}

/* Bit clock: a phase counter that wraps once per bit. A bit is sampled at the
   wrap; at each tone change the phase is pulled towards zero, mid-bit. */
void aprs_bits(aprs_t *s, const int32_t *d, int n)
{
    int k;
    for (k = 0; k < n; k++) {
        int soft = d[k] > 0, prev = s->pll;
        s->pll = (int32_t)((uint32_t)s->pll + s->step_b);
        if (prev > 0 && s->pll < 0) {
            hdlc_bit(s, soft == s->last_bit);           /* NRZI: no change = 1 */
            s->last_bit = soft;
        }
        if (soft != s->last_soft) s->pll -= s->pll / 4;
        s->last_soft = soft;
        s->audio_index++;
    }
}
