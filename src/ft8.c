/* FT8 receiver for core 2. The library in third_party/ft8_lib finds and decodes
   the messages; this file makes the spectrum it works on. C99, as the library is.
   In: the 144.175 MHz step of the filter bank at 25 kS/s. FT8 on 144.174 MHz is
   upper sideband, so audio of f Hz is at f - 1000 Hz here. */
#include <math.h>
#include <string.h>
#include "rxlink.h"
#include "ft8_tables.h"
#include "ft8fine.h"
#include "platform.h"
#include "share.h"
#include "ft8/decode.h"
#include "ft8/encode.h"
#include "ft8/message.h"

#define DECIM  8                        /* 25 kS/s to 3125 S/s, 500 samples per symbol */
#define STEP   250                      /* half a symbol */
#define SUBS   186                      /* half symbols in 15 s */
#define BINS   448                      /* of 6.25 Hz, audio 200 to 3000 Hz */
#define CANDS  200
#define SCORE  6
#define PASSES 3                        /* looks at one period; after each what was found is taken away */
#define CALLS  256
#ifndef _TMS320C6X
rx_block_t g_ft_in[RX_IN];
#endif

static uint8_t f_mag[2][SUBS * 2 * BINS];
#ifdef _TMS320C6X
#pragma DATA_SECTION(f_iq, ".shared")   /* no room in core 2's own RAM: link/c6472_rx.cmd */
#endif
static int16_t f_iq[2][2 * FF_LEN];     /* the same 15 s as samples */
static int f_at;
static int32_t f_x[2 * (FT_TAPS - 1 + RX_BLK)];
static int32_t f_r[2 * FT_N];           /* the last 1000 samples at 3125 S/s, a ring */
static int f_w, f_on, f_sub, f_dec, f_n, f_new, f_nco;
static uint32_t f_next, f_block;
static ft_stat_t f_stat;

static ftx_waterfall_t d_wf;
static ftx_candidate_t d_c[CANDS];
static int d_on, d_i, d_n, d_seen, d_pass, d_row, d_more;
static uint32_t d_block, d_work;
static float d_noise;
static uint8_t d_past[CANDS][FTX_PAYLOAD_LENGTH_BYTES];
static struct { uint32_t n22; char call[12]; } h_call[CALLS];
static int h_n;

/* Callsigns heard in full, to put in place of the hashes in later messages. */
static void save_hash(const char *call, uint32_t n22)
{
    int i;
    for (i = 0; i < CALLS; i++) if (h_call[i].call[0] && h_call[i].n22 == n22) break;
    if (i == CALLS) { i = h_n; h_n = (h_n + 1) % CALLS; }
    h_call[i].n22 = n22;
    strncpy(h_call[i].call, call, 11);
    h_call[i].call[11] = 0;
}

static bool lookup_hash(ftx_callsign_hash_type_t type, uint32_t hash, char *call)
{
    int sh = type == FTX_CALLSIGN_HASH_22_BITS ? 0 : type == FTX_CALLSIGN_HASH_12_BITS ? 10 : 12, i;
    for (i = 0; i < CALLS; i++) {
        if (h_call[i].call[0] && h_call[i].n22 >> sh == hash) { strcpy(call, h_call[i].call); return true; }
    }
    return false;
}
static ftx_callsign_hash_interface_t k_hash = { lookup_hash, save_hash };

void ft_init(void)
{
    int i;
    for (i = 0; i < RX_IN; i++) g_ft_in[i].seq = 0;
    memset(f_x, 0, sizeof f_x);
    memset(f_r, 0, sizeof f_r);
    memset(h_call, 0, sizeof h_call);
    memset(&f_stat, 0, sizeof f_stat);
    f_w = f_on = f_sub = f_dec = f_n = f_new = f_nco = h_n = d_on = 0;
    f_next = 0;
    share_push(&g_ft_stat, &f_stat, SHARE_WORDS(ft_stat_t), 0);
}

/* 0.5 dB steps from 50 dB: receiver noise is near 70, the strongest signal 250. */
static uint8_t level(uint64_t m)
{
    int e = 0, v, s;
    uint64_t t = m;
    if (m < 64) return 0;
    for (s = 32; s; s >>= 1) if (t >> s) { t >>= s; e += s; }
    v = ((e * 1541 + k_ft_log[(m >> (e - 6)) & 63u] + 128) >> 8) - 100;
    return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v);
}

/* 1000-point DFT of the ring as 40 x 25 points, 3.125 Hz apart. */
static void spectrum(uint8_t *out, const int32_t *ring, int first)
{
    static int32_t x[2 * FT_N], y[2 * FT_N];
    int n, k, a, b, i, t;
    for (n = 0, i = 2 * first; n < FT_N; n++) {
        x[2 * n] = (int32_t)(((int64_t)ring[i] * k_ft_hann[n]) >> 15);
        x[2 * n + 1] = (int32_t)(((int64_t)ring[i + 1] * k_ft_hann[n]) >> 15);
        i += 2;
        if (i == 2 * FT_N) i = 0;
    }
    for (b = 0; b < 25; b++) {
        for (k = 0; k < 40; k++) {
            int64_t r = 0, q = 0;
            for (a = 0, t = 0; a < 40; a++) {
                int32_t c = k_ft_w[2 * t], s = k_ft_w[2 * t + 1], u = x[2 * (25 * a + b)], v = x[2 * (25 * a + b) + 1];
                r += (int64_t)u * c + (int64_t)v * s;
                q += (int64_t)v * c - (int64_t)u * s;
                t += 25 * k;
                if (t >= FT_N) t -= FT_N;
            }
            y[2 * (25 * k + b)] = (int32_t)(r >> 15);
            y[2 * (25 * k + b) + 1] = (int32_t)(q >> 15);
        }
    }
    for (n = 0; n < 2 * BINS; n++) {
        const int32_t *p;
        int64_t r = 0, q = 0;
        k = n < BINS ? n - BINS + FT_N : n - BINS;      /* the middle is audio of 1600 Hz */
        p = y + 50 * (k % 40);
        for (b = 0, t = 0; b < 25; b++) {
            int32_t c = k_ft_w[2 * t], s = k_ft_w[2 * t + 1];
            r += (int64_t)p[2 * b] * c + (int64_t)p[2 * b + 1] * s;
            q += (int64_t)p[2 * b + 1] * c - (int64_t)p[2 * b] * s;
            t += k;
            if (t >= FT_N) t -= FT_N;
        }
        r >>= 15;
        q >>= 15;
        out[(n & 1) * BINS + n / 2] = level((uint64_t)(r * r) + (uint64_t)(q * q));
    }
}

/* The 15 s are complete: decode them while the next ones come in. */
static void slot_end(void)
{
    if (d_on) f_stat.late++;
    d_wf.max_blocks = d_wf.num_blocks = SUBS / 2;
    d_wf.num_bins = BINS;
    d_wf.time_osr = d_wf.freq_osr = 2;
    d_wf.block_stride = 4 * BINS;
    d_wf.protocol = FTX_PROTOCOL_FT8;
    d_wf.mag = f_mag[f_w];
    d_block = f_block;
    d_on = 1;
    d_i = -1;
    d_work = 0;
    d_seen = d_pass = d_more = 0;
    d_row = SUBS;
    f_w ^= 1;
    f_on = 0;
}

static void decimate(const int32_t *x)
{
    int64_t r = 0, q = 0;
    int k;
    for (k = 0; k < FT_TAPS; k++) {
        r += (int64_t)x[2 * k] * k_ft_fir[k];
        q += (int64_t)x[2 * k + 1] * k_ft_fir[k];
    }
    f_r[2 * f_n] = (int32_t)(r >> 13);
    f_r[2 * f_n + 1] = (int32_t)(q >> 13);
    if (f_on && f_at < FF_LEN) {
        r >>= 17;
        q >>= 17;
        f_iq[f_w][2 * f_at] = (int16_t)(r > 32767 ? 32767 : r < -32768 ? -32768 : r);
        f_iq[f_w][2 * f_at++ + 1] = (int16_t)(q > 32767 ? 32767 : q < -32768 ? -32768 : q);
    }
    if (++f_n == FT_N) f_n = 0;
    if (++f_new < STEP) return;
    f_new = 0;
    if (!f_on) return;
    spectrum(f_mag[f_w] + f_sub * 2 * BINS, f_r, f_n);
    if (++f_sub == SUBS) slot_end();
}

static void block(const uint32_t *b)
{
    int32_t *x = f_x + 2 * (FT_TAPS - 1);
    uint32_t pos = b[2];
    int i;
    if (pos == RX_NONE) f_on = d_on = 0;
    for (i = 0; i < RX_BLK; i++) {              /* down by 600 Hz: 3 turns in 125 samples */
        int32_t u = (int16_t)(b[3 + i] & 0xFFFFu), v = (int16_t)(b[3 + i] >> 16);
        int32_t c = k_ft_w[2 * f_nco], s = k_ft_w[2 * f_nco + 1];
        x[2 * i] = (int32_t)(((int64_t)u * c + (int64_t)v * s) >> 11);
        x[2 * i + 1] = (int32_t)(((int64_t)v * c - (int64_t)u * s) >> 11);
        f_nco += 24;
        if (f_nco >= FT_N) f_nco -= FT_N;
    }
    for (i = 0; i < RX_BLK; i++) {
        if (pos != RX_NONE && (pos + (uint32_t)i) % RX_SLOT == 0) {
            f_on = 1;
            f_sub = f_new = f_dec = f_at = 0;
            f_block = b[1];
        }
        if (++f_dec == DECIM) { f_dec = 0; decimate(f_x + 2 * i); }
    }
    memmove(f_x, f_x + 2 * RX_BLK, 2 * (FT_TAPS - 1) * sizeof f_x[0]);
}

/* Half the levels are below this: receiver noise, unless the band is full. */
static float median(void)
{
    static uint32_t h[256];
    uint32_t n = SUBS * 2 * BINS, s = 0;
    int i;
    memset(h, 0, sizeof h);
    for (i = 0; i < (int)n; i++) h[d_wf.mag[i]]++;
    for (i = 0; i < 255 && (s += h[i]) < n / 2; i++) { }
    return powf(10.0f, 0.05f * i) * 1.443f;             /* mean of noise is its median / ln 2 */
}

static int report(const ftx_message_t *m, const ftx_candidate_t *c, float power)
{
    static ft_msg_t o;
    char text[4 * FT_TEXT];
    ftx_message_offsets_t f;
    int i;
    memset(text, 0, sizeof text);
    if (ftx_message_decode(m, &k_hash, text, &f) != FTX_MESSAGE_RC_OK) { f_stat.other++; return 1; }
    /* Of this message alone, against the noise in 2500 Hz. FT_SCALE: from the units of one to
       those of the other. */
    o.snr = (int32_t)floorf(10.0f * log10f(power > d_noise * (FT_REST + 0.5f) ? power / d_noise - FT_REST : 0.5f) + FT_SCALE + 0.5f);
    if (o.snr < -30) o.snr = -30;
    o.seq = ++f_stat.messages;
    o.block = d_block;
    o.dt = (2 * c->time_offset + c->time_sub - 2) * 80 - 500;   /* messages start 0.5 s into the period */
    o.hz8 = (uint32_t)(1600 + 50 * c->freq_offset + 25 * c->freq_sub);
    o.kinds = o.starts = 0;
    for (i = 0; i < 3; i++) {
        o.kinds |= ((uint32_t)f.types[i] & 255u) << (8 * i);
        o.starts |= ((uint32_t)f.offsets[i] & 255u) << (8 * i);
    }
    for (i = 0; i < FT_TEXT; i++) {
        const uint8_t *t = (const uint8_t *)text + 4 * i;
        o.text[i] = t[0] | (uint32_t)t[1] << 8 | (uint32_t)t[2] << 16 | (uint32_t)t[3] << 24;
    }
    share_push(&g_ft_out[(o.seq - 1) % FT_OUT], &o, SHARE_WORDS(ft_msg_t), 0);
    return 2;
}

/* A little of the decoding: the search, or one candidate. */
static int step(void)
{
    ftx_message_t m;
    static uint8_t tone[FT8_NN];
    int i;
    if (d_row < SUBS) {                         /* the spectrum once more, of what is left */
        static int32_t x[2 * FT_N];
        const int16_t *q = f_iq[f_w ^ 1];
        int at = (d_row + 1) * STEP - FT_N;
        for (i = 0; i < FT_N; i++, at++) {
            x[2 * i] = at < 0 || at >= FF_LEN ? 0 : (int32_t)q[2 * at] * 16;
            x[2 * i + 1] = at < 0 || at >= FF_LEN ? 0 : (int32_t)q[2 * at + 1] * 16;
        }
        spectrum(f_mag[f_w ^ 1] + d_row++ * 2 * BINS, x, 0);
        return 1;
    }
    if (d_i < 0) {
        d_n = ftx_find_candidates(&d_wf, CANDS, d_c, SCORE);
        if (!d_pass) d_noise = median();
        d_i = d_more = 0;
        return 1;
    }
    if (d_i >= d_n) {
        if (d_more && ++d_pass < PASSES) { d_row = 0; d_i = -1; }
        else { d_on = 0; f_stat.slots++; }
        return 1;
    }
    i = d_i++;
    {
        const ftx_candidate_t *c = &d_c[i];
        uint8_t a[12];
        if (!ff_decode(f_iq[f_w ^ 1], (2 * c->time_offset + c->time_sub - 2) * STEP, 2 * c->freq_offset + c->freq_sub - BINS, a)) return 1;
        a[9] &= 0xF8;
        memcpy(m.payload, a, 10);
        m.hash = 0;
    }
    for (i = 0; i < d_seen; i++) if (!memcmp(d_past[i], m.payload, sizeof m.payload)) return 1;
    if (d_seen == CANDS) return 1;
    memcpy(d_past[d_seen++], m.payload, sizeof m.payload);
    ft8_encode(m.payload, tone);
    i = report(&m, &d_c[d_i - 1], ff_remove(f_iq[f_w ^ 1], tone));
    d_more++;
    return i;
}

int ft_poll(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_ft_in[(f_next + 1) % RX_IN];
    uint32_t t = cycles_now(), seq = slot[0];
    int i, r = 1, fresh = 0;
    if (seq && (int32_t)(seq - (f_next + 1)) >= 0) {
        for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
        fresh = share_ok(b, SHARE_WORDS(rx_block_t));   /* otherwise it is still being written */
    }
    if (fresh) {
        if (b[0] != f_next + 1) { f_stat.lost += b[0] - (f_next + 1); f_on = 0; }
        f_next = b[0];
        block(b);
        f_stat.blocks = f_next;
    } else if (d_on) {
        r = step();
    } else return 0;
    t = (cycles_now() - t) >> 10;
    f_stat.busy += t;
    if (!fresh) { d_work += t; if (!d_on) f_stat.work = d_work; }
    share_push(&g_ft_stat, &f_stat, SHARE_WORDS(ft_stat_t), 0);
    return r;
}
