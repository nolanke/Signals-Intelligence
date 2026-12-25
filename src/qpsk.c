/* 3600 bit/s packet for core 5: 144.950 MHz, FM, a 1650 Hz tone with 1800 phase steps a
   second (QPSK), IL2P with trailing CRC. The mode is the NinoTNC's "3600 QPSK IL2Pc"
   (tarpn.net, N9600A operation); the packets are described in the IL2P specification, draft
   v0.6. In: that step of the filter bank at 25 kS/s. Integers only, so that the PC and the
   DSP get the same. Portable C89.

   FM discriminator, then QP_RX receivers side by side, which differ in their filter: a
   transmitter may or may not raise the high notes. Each keeps 1.3 s of the tone moved to
   0 Hz (12.5 kS/s, 6.94 samples to a symbol), searches it for the sync word, and then
   follows carrier and clock from symbol to symbol. If the header or the first block cannot be
   repaired it was no sync word, and the search goes on from there. */
#include "aprs.h"
#include "platform.h"
#include "qpsk_tables.h"
#include "rxlink.h"
#include "share.h"

#define RING  16384
#define HALF  (RX_BLK / 2)
#define SYM   455111u                   /* samples to a symbol, Q16: 12500 / 1800 */
#define SYNCS 13                        /* symbols that carry the 12 steps of the sync word */
#define KEEP  8
#ifndef _TMS320C6X
rx_block_t g_qp_in[RX_IN];
#endif

typedef struct { int32_t i, q; } cx_t;
enum { SEARCH, HEADER, BLOCK, TRAILER };
typedef struct {
    int state;
    uint32_t find;                      /* SEARCH: sample to try next as the end of a sync word */
    uint32_t begin;                     /* sample at the end of the sync word */
    uint32_t at, frac;                  /* next symbol: sample, and 1/65536 */
    uint32_t back;                      /* sample at which the trailer began */
    cx_t ref, old;                      /* carrier x 256; last symbol */
    int turn;                           /* phase of the last symbol, quarters */
    int bits, have, need;               /* of the byte; bytes */
    int blocks, big, small, block, fixed;       /* big: number of blocks one byte longer than small */
    int len, head;                      /* bytes of the frame so far; of its header */
    int clear, clear_byte;              /* how clear the last symbol was, 0-255; the least of this byte */
    uint8_t in[256], sure[256], frame[QP_MAX];  /* sure: clear_byte of each */
} rx_t;

static aprs_t q_fm;
static int32_t q_dc;
static int16_t q_x[2 * (QP_IF + RX_BLK)];       /* samples, narrower than core 0 sends them: less noise for */
static int16_t q_f[2 * RX_BLK];                 /* the discriminator, which fails suddenly below 10 dB */
static int16_t q_a[QP_TAPS + RX_BLK];           /* audio */
static int16_t q_y[QP_RX][2 * RING];
static uint32_t q_n, q_mix, q_next, q_block;
static rx_t q_rx[QP_RX];
static struct { uint32_t begin; int used; } q_past[KEEP];
static uint32_t q_npast;
static qp_msg_t q_held;                         /* without a right CRC: sent if no receiver has it with one */
static uint32_t q_held_begin;
static int q_holding;                           /* blocks still to wait */
static qp_stat_t q_stat;
static uint8_t q_exp[512], q_log[256];

/* Steps of the sync word F15E48, in quarters of a turn: 11 0, 10 +1, 01 +3, 00 +2. */
static const uint8_t k_step[SYNCS - 1] = { 0, 0, 2, 3, 3, 3, 0, 1, 3, 2, 1, 2 };
/* The nearest of the 16 code words, from the specification */
static const uint8_t k_ham[16] = { 0x00, 0x71, 0x62, 0x13, 0x54, 0x25, 0x36, 0x47,
                                   0x38, 0x49, 0x5A, 0x2B, 0x6C, 0x1D, 0x0E, 0x7F };

static void reset(void)
{
    int i;
    for (i = 0; i < QP_RX; i++) { q_rx[i].state = SEARCH; q_rx[i].find = q_n; }
    for (i = 0; i < KEEP; i++) q_past[i].used = 0;
}

void qp_init(void)
{
    int i, x = 1;
    for (i = 0; i < 255; i++) {
        q_exp[i] = q_exp[i + 255] = (uint8_t)x;
        q_log[x] = (uint8_t)i;
        x <<= 1;
        if (x & 256) x ^= 0x11D;
    }
    for (i = 0; i < RX_IN; i++) g_qp_in[i].seq = 0;
    q_stat.blocks = q_stat.lost = q_stat.busy = q_stat.messages = q_stat.syncs = q_stat.bad = 0;
    q_next = q_block = q_n = q_mix = q_npast = 0;
    q_dc = 0;
    q_fm.pi = q_fm.pq = 0;
    reset();
    share_push(&g_qp_stat, &q_stat, SHARE_WORDS(qp_stat_t), 0);
}

/* ---- Reed-Solomon: GF(256), first root 1 ---- */
static int mul(int a, int b) { return a && b ? q_exp[q_log[a] + q_log[b]] : 0; }

static int syndromes(const uint8_t *b, int n, int roots, uint8_t *s)
{
    int i, j, any = 0;
    for (j = 0; j < roots; j++) {
        int v = 0;
        for (i = 0; i < n; i++) v = mul(v, q_exp[j]) ^ b[i];
        s[j] = (uint8_t)v;
        any |= v;
    }
    return any;
}

/* Repairs b in place. Bytes repaired, or -1. The nout bytes numbered in out[] are doubtful:
   one of these costs one of the roots, any other wrong byte two. */
static int repair(uint8_t *b, int n, int roots, const int *out, int nout)
{
    uint8_t s[16], l[17], p[17], t[17], w[16];
    int i, k, len = nout, m = 1, last = 1, found = 0;
    if (!syndromes(b, n, roots, s)) return 0;
    for (i = 0; i <= roots; i++) l[i] = 0;
    l[0] = 1;
    for (k = 0; k < nout; k++) for (i = k + 1; i > 0; i--) l[i] = (uint8_t)(l[i] ^ mul(l[i - 1], q_exp[n - 1 - out[k]]));
    for (i = 0; i <= roots; i++) p[i] = l[i];
    for (k = nout; k < roots; k++) {                    /* Berlekamp-Massey */
        int d = s[k], f;
        for (i = 1; i <= len; i++) d ^= mul(l[i], s[k - i]);
        if (!d) { m++; continue; }
        f = q_exp[q_log[d] + 255 - q_log[last]];
        for (i = 0; i <= roots; i++) t[i] = l[i];
        for (i = m; i <= roots; i++) l[i] = (uint8_t)(l[i] ^ mul(f, p[i - m]));
        if (2 * len <= k + nout) {
            for (i = 0; i <= roots; i++) p[i] = t[i];
            len = k + 1 + nout - len;
            last = d;
            m = 1;
        } else m++;
    }
    if (2 * len > roots + nout) return -1;
    for (i = 0; i < roots; i++) {                       /* s * l, below x^roots */
        int v = 0;
        for (k = 0; k <= i && k <= len; k++) v ^= mul(l[k], s[i - k]);
        w[i] = (uint8_t)v;
    }
    for (i = 0; i < n && found < len; i++) {            /* a byte is wrong if l(1/x) = 0 */
        int x = n - 1 - i, inv = (255 - x) % 255, v = 0, o = 0, d = 0;
        for (k = 0; k <= len; k++) v ^= mul(l[k], q_exp[inv * k % 255]);
        if (v) continue;
        for (k = 0; k < roots; k++) o ^= mul(w[k], q_exp[inv * k % 255]);
        for (k = 1; k <= len; k += 2) d ^= mul(l[k], q_exp[inv * (k - 1) % 255]);
        if (!d) return -1;
        if (o) b[i] = (uint8_t)(b[i] ^ mul(q_exp[x], q_exp[q_log[o] + 255 - q_log[d]]));
        found++;
    }
    return found == len && !syndromes(b, n, roots, s) ? len : -1;
}

/* x^9 + x^4 + 1, from the figure in the specification */
static void unscramble(const uint8_t *in, uint8_t *out, int n)
{
    uint32_t s = 0x1F0u;
    int i, k;
    for (i = 0; i < n; i++) {
        int v = 0;
        for (k = 7; k >= 0; k--) {
            uint32_t b = (uint32_t)in[i] >> k & 1u;
            v = v << 1 | (int)((b ^ s) & 1u);
            s = (s >> 1 | b << 8) ^ b << 3;
        }
        out[i] = (uint8_t)v;
    }
}

/* ---- Frames ---- */
static int bits_of(const uint8_t *h, int from, int n, int bit)
{
    int v = 0;
    while (n--) v = v << 1 | (h[from++] >> bit & 1);
    return v;
}

/* The 13 bytes back into an AX.25 header. 0: cannot be one. */
static int header(rx_t *r, const uint8_t *h)
{
    static const uint8_t k_pid[16] = { 0, 0, 0x10, 0x01, 0x06, 0x07, 0x08, 0, 0, 0, 0, 0xCC, 0xCD, 0xCE, 0xCF, 0xF0 };
    static const uint8_t k_u[8] = { 0x2F, 0x43, 0x0F, 0x63, 0x87, 0x03, 0xAF, 0xE3 };
    int i, n = bits_of(h, 2, 10, 7), pid = bits_of(h, 1, 4, 6), c = bits_of(h, 5, 7, 6), cmd = 1, ctl;
    uint8_t *f = r->frame;
    r->len = 0;
    if (h[1] >> 7) {
        for (i = 0; i < 12; i++) {
            int v = (h[i] & 63) + 32;
            if (!(v == ' ' || (v >= '0' && v <= '9') || (v >= 'A' && v <= 'Z'))) return 0;
            f[i < 6 ? i : i + 1] = (uint8_t)(v << 1);
        }
        if (f[0] == ' ' << 1 || f[7] == ' ' << 1) return 0;
        ctl = c >> 6 << 4;
        if (pid == 0) {
            ctl |= (c >> 3 & 7) << 5 | (c & 3) << 2 | 1;
            cmd = c >> 2 & 1;
        } else if (pid == 1 || h[0] >> 6 & 1) {
            ctl |= k_u[c >> 3 & 7];
            cmd = c >> 2 & 1;
        } else ctl |= (c >> 3 & 7) << 5 | (c & 7) << 1;
        f[6] = (uint8_t)(cmd << 7 | 0x60 | h[12] >> 4 << 1);
        f[13] = (uint8_t)((1 - cmd) << 7 | 0x61 | (h[12] & 15) << 1);
        f[14] = (uint8_t)ctl;
        r->len = 15;
        if (pid > 1) {
            if (!k_pid[pid]) return 0;
            f[r->len++] = k_pid[pid];
        }
    } else {                                            /* the whole frame comes as payload */
        if (n < 15 || h[12] || h[0] & 0x7F || h[1]) return 0;
        for (i = 2; i < 12; i++) if (h[i] & 0x7F) return 0;
    }
    r->head = r->len;
    r->blocks = (n + 238) / 239;
    r->small = n ? n / r->blocks : 0;
    r->big = n ? n % r->blocks : 0;
    r->block = 0;
    return 1;
}

static void send(qp_msg_t *o, uint32_t begin)
{
    int i;
    for (i = 0; i < KEEP; i++) {                        /* another receiver had it */
        int32_t d = (int32_t)(begin - q_past[i].begin);
        if (q_past[i].used && d > -40 && d < 40) return;
    }
    q_past[q_npast % KEEP].begin = begin;
    q_past[q_npast++ % KEEP].used = 1;
    o->seq = ++q_stat.messages;
    share_push(&g_qp_out[(o->seq - 1) % QP_OUT], o, SHARE_WORDS(qp_msg_t), 0);
}

static void release(void)
{
    q_holding = 0;
    send(&q_held, q_held_begin);
}

static void report(const rx_t *r, int which, int crc)
{
    static qp_msg_t o;
    int i;
    for (i = 0; i < QP_MAX / 4; i++) o.data[i] = 0;
    for (i = 0; i < r->len; i++) o.data[i / 4] |= (uint32_t)r->frame[i] << (8 * (i & 3));
    o.block = q_block - (q_n - r->begin) / HALF;
    o.len = (uint32_t)r->len;
    o.how = (uint32_t)which | (uint32_t)r->fixed << 8 | (uint32_t)crc << 16;
    if (crc) { send(&o, r->begin); return; }
    if (q_holding) {
        int32_t d = (int32_t)(r->begin - q_held_begin);
        if (d > -40 && d < 40) return;
        release();
    }
    q_held = o;
    q_held_begin = r->begin;
    q_holding = 3;
}

static int trailer(const rx_t *r)
{
    uint32_t c = 0;
    int i, k, d;
    for (i = 0; i < 4; i++) {
        int best = 0, least = 9;
        for (k = 0; k < 16; k++) {
            int x = (r->in[i] ^ k_ham[k]) & 127;
            for (d = 0; x; x &= x - 1) d++;
            if (d < least) { least = d; best = k; }
        }
        c = c << 4 | (uint32_t)best;
    }
    return c == (aprs_crc16(r->frame, (uint32_t)r->len) ^ 0xFFFFu);
}

static void next_part(rx_t *r)
{
    r->have = 0;
    if (r->block < r->blocks) {
        r->state = BLOCK;
        r->need = r->small + (r->block < r->big) + 16;
    } else {
        r->state = TRAILER;
        r->need = 4;
        r->back = r->at;
    }
}

static void search_from(rx_t *r, uint32_t at) { r->state = SEARCH; r->find = at; }

/* The n least sure of the bytes of a part, worst first. */
static void doubtful(const rx_t *r, int *out, int n)
{
    int i, k, j;
    for (i = 0; i < n; i++) {
        out[i] = -1;
        for (k = 0; k < r->need; k++) {
            for (j = 0; j < i && out[j] != k; j++) { }
            if (j == i && (out[i] < 0 || r->sure[k] < r->sure[out[i]])) out[i] = k;
        }
    }
}

/* Two check bytes repair one wrong byte, or two if it is known which. Nothing is left over to
   check these with, but a header has little freedom: 1 of 700 random ones passes. Bytes
   repaired, or -1. */
static int read_header(rx_t *r)
{
    static const uint8_t k_pair[6][2] = { {0, 1}, {0, 2}, {1, 2}, {0, 3}, {1, 3}, {2, 3} };
    uint8_t b[15], h[13];
    int bad[4], two[2], i, k, e;
    for (i = -1; i < 6; i++) {
        for (k = 0; k < 15; k++) b[k] = r->in[k];
        if (i == 0) doubtful(r, bad, 4);
        if (i >= 0) { two[0] = bad[k_pair[i][0]]; two[1] = bad[k_pair[i][1]]; }
        e = repair(b, 15, 2, two, i < 0 ? 0 : 2);
        if (e < 0) continue;
        unscramble(b, h, 13);
        if (header(r, h)) return e;
    }
    return -1;
}

/* A block of n bytes, 16 of them to check the rest. */
static int read_block(rx_t *r, int n)
{
    uint8_t b[256];
    int bad[12], k, e, nout;
    for (nout = 0; nout <= 12; nout += 4) {
        for (k = 0; k < n; k++) b[k] = r->in[k];
        if (nout == 4) doubtful(r, bad, 12);
        e = repair(b, n, 16, bad, nout);
        if (e < 0) continue;
        for (k = 0; k < n; k++) r->in[k] = b[k];
        return e;
    }
    return -1;
}

/* All bytes of a part are there. */
static void part(rx_t *r, int which)
{
    int n = r->need, e;
    if (r->state == HEADER) {
        e = read_header(r);
        if (e < 0) { search_from(r, r->begin + 1); return; }
        r->fixed = e;
        next_part(r);
    } else if (r->state == BLOCK) {
        e = read_block(r, n);
        if (e < 0) {
            if (which == 0) q_stat.bad++;
            search_from(r, r->block ? r->at : r->begin + 1);
            return;
        }
        unscramble(r->in, r->frame + r->len, n - 16);
        r->len += n - 16;
        r->fixed += e;
        r->block++;
        next_part(r);
    } else {
        e = trailer(r);
        /* Some send no CRC. Without it only what needed no repair is believed. */
        if (e || (r->blocks && !r->fixed)) report(r, which, e);
        else if (which == 0) q_stat.bad++;
        search_from(r, (e ? r->at : r->back) - 2 * (SYM >> 16));
    }
}

/* ---- Symbols ---- */
static const int16_t *sample(int c, uint32_t n) { return q_y[c] + 2 * (n % RING); }

/* The signal between samples, cubic. frac: 1/65536 */
static cx_t between(int c, uint32_t n, uint32_t frac)
{
    int32_t u = (int32_t)(frac >> 1), a = u + 32768, b = u - 32768, d = u - 65536, k[4], i;
    int32_t ub = (int32_t)(((int64_t)u * b) >> 15), ad = (int32_t)(((int64_t)a * d) >> 15);
    cx_t y;
    k[0] = (int32_t)(-((int64_t)ub * d) / 196608);              /* 6 * 2^15 */
    k[1] = (int32_t)(((int64_t)ad * b) / 65536);
    k[2] = (int32_t)(-((int64_t)ad * u) / 65536);
    k[3] = (int32_t)(((int64_t)ub * a) / 196608);
    y.i = y.q = 0;
    for (i = 0; i < 4; i++) {
        const int16_t *s = sample(c, n - 1u + (uint32_t)i);
        y.i += (k[i] * s[0]) >> 2;
        y.q += (k[i] * s[1]) >> 2;
    }
    y.i >>= 13;
    y.q >>= 13;
    return y;
}

static cx_t turned(cx_t v, int quarters)
{
    cx_t y;
    switch (quarters & 3) {
    case 0: return v;
    case 1: y.i = -v.q; y.q = v.i; return y;
    case 2: y.i = -v.i; y.q = -v.q; return y;
    }
    y.i = v.q; y.q = -v.i;
    return y;
}

/* How much the 13 symbols before n are the sync word: 0-256. fine: with frac. */
static int32_t alike(int c, uint32_t n, uint32_t frac, int fine, cx_t *y)
{
    int64_t sum = 0, all = 0;
    int k;
    for (k = 0; k < SYNCS; k++) {
        uint32_t p = (uint32_t)(SYNCS - 1 - k) * SYM - frac;    /* before n; -frac may wrap */
        if (fine) {
            uint32_t w = (p + 0xFFFFu) >> 16;
            if (k == SYNCS - 1) y[k] = between(c, n, frac);
            else y[k] = between(c, n - w, (w << 16) - p);
        } else {
            const int16_t *s = sample(c, n - ((p + 0x8000u) >> 16));
            y[k].i = s[0];
            y[k].q = s[1];
        }
        all += (int64_t)y[k].i * y[k].i + (int64_t)y[k].q * y[k].q;
        if (k) {
            cx_t t = turned(y[k - 1], k_step[k - 1]);
            sum += (int64_t)y[k].i * t.i + (int64_t)y[k].q * t.q;
        }
    }
    if (all < SYNCS * 64 || sum <= 0) return 0;
    return (int32_t)(sum * 256 * SYNCS / (SYNCS - 1) / all);
}

/* 1: moved on */
static int search(rx_t *r, int c)
{
    cx_t y[SYNCS], t;
    uint32_t n, best_n = 0, best_f = 0, f;
    int32_t best = 0, v;
    int k;
    for (;; r->find++) {
        if ((int32_t)(q_n - r->find) < 10) return 0;
        if (alike(c, r->find, 0, 0, y) > 110) break;
    }
    for (n = r->find; n < r->find + 6; n++) {
        for (f = 0; f < 65536u; f += 8192u) {
            v = alike(c, n, f, 1, y);
            if (v > best) { best = v; best_n = n; best_f = f; }
        }
    }
    if (best < 160) { r->find += 6; return 1; }
    alike(c, best_n, best_f, 1, y);
    if (c == 0) q_stat.syncs++;
    r->begin = best_n;
    r->ref.i = r->ref.q = 0;
    r->turn = 0;
    for (k = 0; k < SYNCS; k++) {
        if (k) r->turn += k_step[k - 1];
        t = turned(y[k], -r->turn);
        r->ref.i += t.i * 256 / SYNCS;
        r->ref.q += t.q * 256 / SYNCS;
    }
    r->turn &= 3;
    r->clear = r->clear_byte = 255;
    r->old = y[SYNCS - 1];
    r->frac = best_f + SYM;
    r->at = best_n + (r->frac >> 16);
    r->frac &= 0xFFFFu;
    r->bits = 1;
    r->have = 0;
    r->need = 15;
    r->state = HEADER;
    return 1;
}

static int symbol(rx_t *r, int c)
{
    static const uint8_t k_bits[4] = { 3, 2, 0, 1 };
    cx_t y, m, z, t;
    int32_t ri = r->ref.i >> 8, rq = r->ref.q >> 8, p = ri * ri + rq * rq, late;
    uint32_t f;
    int turn, clear;
    if ((int32_t)(q_n - r->at) < 6) return 0;
    y = between(c, r->at, r->frac);
    f = r->frac + 65536u * 4u - SYM / 2u;               /* half a symbol before */
    m = between(c, r->at - 4u + (f >> 16), f & 0xFFFFu);
    z.i = (int32_t)(((int64_t)y.i * ri + (int64_t)y.q * rq) >> 8);
    z.q = (int32_t)(((int64_t)y.q * ri - (int64_t)y.i * rq) >> 8);
    if ((z.i < 0 ? -z.i : z.i) >= (z.q < 0 ? -z.q : z.q)) turn = z.i >= 0 ? 0 : 2;
    else turn = z.q >= 0 ? 1 : 3;
    t = turned(y, -turn);
    r->ref.i += (t.i * 256 - r->ref.i) / 16;
    r->ref.q += (t.q * 256 - r->ref.q) / 16;
    /* Between two symbols the signal crosses 0 half-way: if it is nearer the new one, we are late. */
    late = p < 16 ? 0 : (int32_t)(((int64_t)m.i * (y.i - r->old.i) + (int64_t)m.q * (y.q - r->old.q)) * (int64_t)(SYM / 64u) / p);
    if (late > 16384) late = 16384;
    if (late < -16384) late = -16384;
    r->frac += SYM - (uint32_t)late;
    r->at += r->frac >> 16;
    r->frac &= 0xFFFFu;
    r->old = y;
    r->bits = r->bits << 2 | k_bits[(turn - r->turn) & 3];
    r->turn = turn;
    /* How far from the border between two phases. The bits depend on this symbol and the last. */
    clear = (z.i < 0 ? -z.i : z.i) - (z.q < 0 ? -z.q : z.q);
    if (clear < 0) clear = -clear;
    clear = p < 16 ? 0 : (int)((int64_t)clear * 32768 / p);     /* 128: a perfect symbol */
    if (clear > 255) clear = 255;
    if (clear < r->clear_byte) r->clear_byte = clear;
    if (r->clear < r->clear_byte) r->clear_byte = r->clear;
    r->clear = clear;
    if (r->bits & 256) {
        r->sure[r->have] = (uint8_t)r->clear_byte;
        r->in[r->have++] = (uint8_t)r->bits;
        r->bits = 1;
        r->clear_byte = 255;
        if (r->have == r->need) part(r, c);
    }
    return 1;
}

int qp_poll(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    int16_t *RESTRICT x = q_x + 2 * QP_IF;
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_qp_in[(q_next + 1) % RX_IN];
    uint32_t t, seq = slot[0], got;
    int i, k, c;
    if ((int32_t)(seq - (q_next + 1)) < 0 || seq == 0) return 0;
    for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, SHARE_WORDS(rx_block_t))) return 0;
    t = cycles_now();
    got = q_stat.messages;
    q_stat.lost += b[0] - (q_next + 1);
    if (b[0] != q_next + 1 || b[1] != q_block + 1) reset();
    q_next = b[0];
    q_block = b[1];
    for (i = 0; i < 2 * QP_IF; i++) q_x[i] = q_x[2 * RX_BLK + i];
    for (i = 0; i < RX_BLK; i++) {
        x[2 * i] = (int16_t)(b[3 + i] & 0xFFFFu);
        x[2 * i + 1] = (int16_t)(b[3 + i] >> 16);
    }
    for (i = 0; i < QP_TAPS; i++) q_a[i] = q_a[RX_BLK + i];
    for (i = 0; i < RX_BLK; i++) {
        const int16_t *RESTRICT p = q_x + 2 * i + 2;
        int32_t si = 1 << 14, sq = 1 << 14;
        for (k = 0; k < QP_IF; k++) {
            si += p[2 * k] * k_qp_if[k];
            sq += p[2 * k + 1] * k_qp_if[k];
        }
        si >>= 15;
        sq >>= 15;
        q_f[2 * i] = (int16_t)(si > 32767 ? 32767 : si < -32768 ? -32768 : si);
        q_f[2 * i + 1] = (int16_t)(sq > 32767 ? 32767 : sq < -32768 ? -32768 : sq);
    }
    aprs_fm_disc(&q_fm, q_f, q_a + QP_TAPS, RX_BLK);
    for (i = 0; i < RX_BLK; i++) {                      /* a station off frequency is a steady offset */
        int32_t v = q_a[QP_TAPS + i] - (q_dc >> 7);
        q_dc += v;
        q_a[QP_TAPS + i] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
    }
    for (i = 0; i < HALF; i++) {
        int32_t wi = k_qp_mix[2 * q_mix], wq = k_qp_mix[2 * q_mix + 1];
        for (c = 0; c < QP_RX; c++) {
            const int16_t *a = q_a + 2 * i + 2;
            const int16_t *RESTRICT h = k_qp_fir[c];
            int32_t si = 0, sq = 0, yi, yq;
            int16_t *y = q_y[c] + 2 * (q_n % RING);
            for (k = 0; k < QP_TAPS; k++) {
                si += (a[k] * h[2 * k]) >> 4;
                sq += (a[k] * h[2 * k + 1]) >> 4;
            }
            si >>= 10;
            sq >>= 10;
            yi = (int32_t)(((int64_t)si * wi + (int64_t)sq * wq) >> 15);
            yq = (int32_t)(((int64_t)sq * wi - (int64_t)si * wq) >> 15);
            y[0] = (int16_t)(yi > 32767 ? 32767 : yi < -32768 ? -32768 : yi);
            y[1] = (int16_t)(yq > 32767 ? 32767 : yq < -32768 ? -32768 : yq);
        }
        q_n++;
        if (++q_mix == QP_MIX) q_mix = 0;
    }
    for (c = 0; c < QP_RX; c++) while (q_rx[c].state == SEARCH ? search(&q_rx[c], c) : symbol(&q_rx[c], c)) { }
    if (q_holding && --q_holding == 0) release();
    q_stat.blocks++;
    q_stat.busy += (cycles_now() - t) >> 10;
    share_push(&g_qp_stat, &q_stat, SHARE_WORDS(qp_stat_t), 0);
    return q_stat.messages != got ? 2 : 1;
}
