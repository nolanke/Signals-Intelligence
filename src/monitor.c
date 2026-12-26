/* See monitor.h. */
#ifdef _TMS320C6X
#include <c6x.h>
#pragma DATA_ALIGN(k_proto, 8)
#pragma DATA_ALIGN(k_mon_tw, 8)
#endif
#include "monitor.h"
#include "keyup.h"
#include "weak.h"
#include "rxlink.h"
#include "share.h"
#include "packet.h"             /* and aprs_atan2 */

/* Where step b is in arrays of all steps; b from -MON_M to 2 MON_M - 1. */
static int at(int b) { return b < 0 ? b + MON_M : b >= MON_M ? b - MON_M : b; }
#define HIST (2 * (MON_TAPS - MON_HOP))
#define HANG 20                 /* blocks a channel stays open: 0.5 s */
#define HOLD 1172               /* the same for pictures: 30 s */
#define OPEN_RATIO  320         /* 1.25: see block_level() */
#define CLOSE_RATIO 384         /* 1.5 */
#define BAND_CROWD 12           /* the same, for the list of all frequencies */
#define OVERLOAD (1u << 21)      /* -21 dB: 144.950 comes in at -7 and overloads */
#define CROWD 5                 /* this many opening at once is overload */

#ifdef _TMS320C6X
#pragma DATA_ALIGN(m_x, 8)
#pragma DATA_ALIGN(m_f, 8)
#pragma DATA_ALIGN(m_g, 8)
#endif
static int16_t m_x[HIST + 2 * MON_MAX];
static int16_t m_f[2 * MON_M], m_g[2 * MON_M];
static int16_t m_iq[MON_CH][2 * MON_BLK];
static int16_t m_fm[MON_VOICE][MON_ATAPS - 2 + MON_BLK];
static uint8_t m_row[MON_CH];           /* whose row of m_fm; only some channels need one */
static int m_hang[MON_CH];
static uint8_t m_weak[MON_CH];          /* MON_INPUT: its place in weak.c + 1 */
static int32_t m_dc[2];                 /* step 0: the dongle's own offset, times 256 */
static int m_lo, m_part;         /* MON_BEACON: place in its oscillator, blocks of the 8 done */
static int16_t m_two[2 * (MON_BTAPS - 1 + MON_BLK)];    /* MON_BETWEEN: half the sum of its two steps */
static int m_fill, m_odd;
static uint32_t m_block;
mon_level_t g_mon_level[MON_CH];
mon_audio_t g_mon_ring[MON_RING];
uint32_t g_mon_count, g_mon_hash, g_mon_late;
int g_mon_nch;
mon_band_t g_mon_band[MON_M];
static struct { uint64_t p, pp; } m_sum[MON_M];
static struct { int64_t r, i; } m_twin[MON_HOP];
static uint8_t m_image[MON_HOP];                /* twin_block(): step b and -b are one signal */
uint32_t g_mon_slip;

void mon_init(void)
{
    int i;
    for (i = 0; i < HIST; i++) m_x[i] = 0;
    m_fill = m_odd = 0;
    m_dc[0] = m_dc[1] = 0;
    m_block = g_mon_count = 0;
    g_mon_hash = 2166136261u;
    g_mon_nch = 0;
    g_mon_slip = 0;
    g_mon_late = 0;
    sb_clear();
    ku_init();
    wk_init();
    for (i = 0; i < MON_HOP; i++) { m_twin[i].r = m_twin[i].i = 0; m_image[i] = 0; }
    for (i = 0; i < MON_M; i++) {
        m_sum[i].p = m_sum[i].pp = 0;
        g_mon_band[i].power = g_mon_band[i].heard = 0;
        g_mon_band[i].count = 0;
    }
}

#define NEEDS_ROW(mode) ((mode) == MON_FM || (mode) == MON_PICTURE || (mode) == MON_BETWEEN || (mode) == MON_BEACON || (mode) == MON_INPUT)
int mon_channels(const int8_t *list, int n)
{
    int c, usb = 0, pk = 0, two = 0, slow = 0, rows = 0, weak = 0;
    if (n < 1 || n > MON_CH) return 0;
    for (c = 0; c < n; c++) {
        if (list[2 * c] < -MON_M / 2 || list[2 * c] >= MON_M / 2) return 0;
        if (list[2 * c + 1] < MON_FM || list[2 * c + 1] > MON_INPUT) return 0;
        if (list[2 * c + 1] == MON_INPUT && ++weak > WK_CH) return 0;
        if (list[2 * c + 1] == MON_BEACON && slow++) return 0;
        if (list[2 * c + 1] == MON_BETWEEN && (two++ || list[2 * c] >= MON_M / 2 - 1)) return 0;
        if ((list[2 * c + 1] == MON_USB || list[2 * c + 1] == MON_USB_UP) && usb++) return 0;
        if (list[2 * c + 1] == MON_PACKET && ++pk > PK_CH) return 0;
        if (NEEDS_ROW(list[2 * c + 1]) && ++rows > MON_VOICE) return 0;
    }
    for (c = rows = weak = 0; c < n; c++) {
        m_row[c] = (uint8_t)(NEEDS_ROW(list[2 * c + 1]) ? rows++ : 0);
        g_mon_level[c].bin = list[2 * c];
        m_weak[c] = (uint8_t)(list[2 * c + 1] == MON_INPUT ? ++weak : 0);
        g_mon_level[c].mode = (int8_t)(m_weak[c] ? MON_FM : list[2 * c + 1]);
        if (list[2 * c + 1] == MON_USB || list[2 * c + 1] == MON_USB_UP) rx_up(list[2 * c + 1] == MON_USB_UP);
        g_mon_level[c].power = 0;
        g_mon_level[c].ratio = 0;
        g_mon_level[c].open = 0;
        m_hang[c] = 0;
    }
    m_lo = m_part = 0;
    ku_init();
    wk_init();
    g_mon_nch = n;
    return 1;
}

/* Mean power, and mean(p*p) / mean(p)^2 in 1/256. An FM carrier has a steady
   envelope and gives 1; noise gives 2, whatever its strength. */
static void block_level(const int16_t *RESTRICT x, mon_level_t *l)
{
    static uint32_t p[MON_BLK];
    uint32_t all = 0, s = 0, s2 = 0;
    int k, sh = 0;
    double r;
    for (k = 0; k < MON_BLK; k++) {
        p[k] = (uint32_t)(x[2 * k] * x[2 * k]) + (uint32_t)(x[2 * k + 1] * x[2 * k + 1]);
        all |= p[k];
    }
    while (all >> sh > 2047u) sh++;
    for (k = 0; k < MON_BLK; k++) {
        uint32_t q = p[k] >> sh;
        s += q;
        s2 += q * q;
    }
    l->power = (s / MON_BLK) << sh;
    r = s ? 256.0 * MON_BLK * s2 / ((double)s * s) : 65535.0;
    l->ratio = (uint16_t)(r > 65535.0 ? 65535.0 : r);
}

/* A signal beside a channel reaches it too, but is stronger where it belongs; a
   very strong one leaks two steps. If the dongle's stream slips by a byte, a
   mirror image appears as far on the other side of the centre, and may be the stronger
   one. If both places are on the list, neither opens; but the net on 144.330 must not
   shut RV62. Needs band_block(). */
static int is_leak(int c)
{
    int b = g_mon_level[c].bin, d;
    uint32_t p;
    if (g_mon_level[c].mode == MON_BETWEEN && g_mon_band[at(b + 1)].power > g_mon_band[at(b)].power) b++;
    p = b ? g_mon_band[at(b)].power : g_mon_level[c].power;             /* without the offset, see centre() */
    if (b > -MON_HOP && b < MON_HOP && m_image[b < 0 ? -b : b]) {
        for (d = 0; d < g_mon_nch; d++) if (g_mon_level[d].bin == -b && g_mon_level[d].mode != MON_USB_UP) return 1;
    }
    for (d = -2; d <= 2; d++) {
        uint32_t q = g_mon_band[at(b + d)].power;
        if (d == 0) continue;
        if (d == 2 || d == -2) q /= 1000u;
        if (q > p) return 1;
    }
    return b && g_mon_band[at(-b)].power / 2u > p;
}

/* The audio core 4 made of the upper sideband channel some blocks ago (ssb.c). Always
   from the same block back, so that the order in the ring does not depend on timing. */
void mon_ssb(uint32_t now)
{
    static uint32_t w[SHARE_WORDS(sb_out_t)];
    mon_audio_t *o = &g_mon_ring[g_mon_count % MON_RING];
    uint32_t h = g_mon_hash;
    int c, k;
    for (c = 0; c < g_mon_nch && g_mon_level[c].mode != MON_USB && g_mon_level[c].mode != MON_USB_UP; c++) { }
    if (c == g_mon_nch || now < SB_AFTER) return;
    if (!sb_take(now - SB_AFTER, w)) { g_mon_late++; return; }
    for (k = 0; k < MON_AUDIO; k++) {
        o->pcm[k] = (int16_t)(w[3 + k / 2] >> (16 * (k & 1)) & 0xFFFFu);
        h = (h ^ (uint16_t)o->pcm[k]) * 16777619u;
    }
    o->ch = (uint32_t)c | w[0];
    o->block = w[1];
    o->power = w[2];
    g_mon_hash = (h ^ (w[0] >> 23)) * 16777619u;
    g_mon_count++;
}

static void demod(int c, int sig)
{
    mon_audio_t *o = &g_mon_ring[g_mon_count % MON_RING];
    const int16_t *RESTRICT x = m_iq[c];
    int16_t *RESTRICT f = m_fm[m_row[c]];
    int32_t pi = x[0], pq = x[1];
    uint32_t h = g_mon_hash;
    int k, j;
    for (k = 0; k < MON_BLK; k++) {
        int32_t i = x[2 * k], q = x[2 * k + 1];
        int32_t v = aprs_atan2(q * pi - i * pq, i * pi + q * pq);
        f[MON_ATAPS - 2 + k] = (int16_t)(v > 32767 ? 32767 : v);
        pi = i;
        pq = q;
    }
    for (k = 0; k < MON_AUDIO; k++) {
        const int16_t *p = f + 2 * k;
        int32_t a = 1 << 13;
        for (j = 0; j < MON_ATAPS; j++) a += p[j] * k_audio[j];
        a >>= 14;
        o->pcm[k] = (int16_t)(a > 32767 ? 32767 : a < -32768 ? -32768 : a);
        h = (h ^ (uint16_t)o->pcm[k]) * 16777619u;
    }
    for (k = 0; k < MON_ATAPS - 2; k++) f[k] = f[MON_BLK + k];
    o->ch = (uint32_t)c | (sig ? 256u : 0);
    o->block = m_block;
    o->power = g_mon_level[c].power;
    g_mon_hash = h;
    if (g_mon_level[c].mode == MON_FM) tn_send(o);
    g_mon_count++;
}

/* The sum of two steps is louder where they overlap: make it level, 8 kHz to both sides. */
static void between(int16_t *RESTRICT y)
{
    int k, j;
    for (k = 0; k < 2 * MON_BLK; k++) {
        int32_t a = 1 << 13;
        for (j = 0; j < MON_BTAPS; j++) a += m_two[k + 2 * j] * k_between[j];
        a >>= 14;
        y[k] = (int16_t)(a > 32767 ? 32767 : a < -32768 ? -32768 : a);
    }
    for (k = 0; k < 2 * (MON_BTAPS - 1); k++) m_two[k] = m_two[2 * MON_BLK + k];
}

/* See MON_BEACON. The filter's past is kept in m_fm, which this channel does not need. */
static void beacon(int c)
{
    static int16_t pcm[MON_AUDIO];
    int16_t *RESTRICT x = m_iq[c], *RESTRICT old = m_fm[m_row[c]];
    int16_t *o = pcm + m_part * (MON_AUDIO / 8);
    int k, j;
    for (k = 0; k < MON_BLK; k++) {
        int32_t i = x[2 * k], q = x[2 * k + 1], u = k_beacon_lo[2 * m_lo], v = k_beacon_lo[2 * m_lo + 1];
        x[2 * k] = (int16_t)((i * u - q * v + 32768) >> 16);        /* halved: it may turn into a corner */
        x[2 * k + 1] = (int16_t)((i * v + q * u + 32768) >> 16);
        if (++m_lo == 50) m_lo = 0;
    }
    for (k = 0; k < 2 * MON_BLK; k++) {                 /* I and Q in turn: 20 of each */
        int32_t a = 1 << 10;
        int at0 = k - 2 * (MON_CTAPS - 1);
        if (k % 64 < 62) continue;
        for (j = 0; j < MON_CTAPS; j++) {
            int n = at0 + 2 * j;
            a += (n < 0 ? old[n + 2 * (MON_CTAPS - 1)] : x[n]) * k_beacon[j];
        }
        a >>= 11;
        *o++ = (int16_t)(a > 32767 ? 32767 : a < -32768 ? -32768 : a);
    }
    for (k = 0; k < 2 * (MON_CTAPS - 1); k++) old[k] = x[2 * MON_BLK - 2 * (MON_CTAPS - 1) + k];
    if (++m_part == 8) {
        mon_audio_t *r = &g_mon_ring[g_mon_count % MON_RING];
        m_part = 0;
        for (k = 0; k < MON_AUDIO; k++) r->pcm[k] = pcm[k];
        r->ch = (uint32_t)c;
        r->block = m_block;
        r->power = g_mon_level[c].power;
        g_mon_count++;
    }
}

/* Step 0 has the dongle's own offset in it, a steady carrier: take away its slow mean. A real
   signal is some Hz off and has a mean near 0. While one is there the mean moves little. */
static void centre(int16_t *RESTRICT x, int open)
{
    int32_t a = 0, b = 0, r, i;
    int k;
    if (m_dc[0] == 0 && m_dc[1] == 0) {                 /* the start */
        for (k = 0; k < MON_BLK; k++) { a += x[2 * k]; b += x[2 * k + 1]; }
        m_dc[0] = a / MON_BLK * 256;
        m_dc[1] = b / MON_BLK * 256;
        a = b = 0;
    }
    r = (m_dc[0] + 128) >> 8;
    i = (m_dc[1] + 128) >> 8;
    for (k = 0; k < MON_BLK; k++) {
        int32_t u = x[2 * k], v = x[2 * k + 1];
        a += u;
        b += v;
        u -= r;
        v -= i;
        x[2 * k] = (int16_t)(u > 32767 ? 32767 : u < -32768 ? -32768 : u);
        x[2 * k + 1] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
    }
    m_dc[0] += (a / MON_BLK * 256 - m_dc[0]) / (open ? 64 : 8);
    m_dc[1] += (b / MON_BLK * 256 - m_dc[1]) / (open ? 64 : 8);
}

static void block(void)
{
    static uint8_t sig[MON_CH];
    int c, k, was, fresh = 0, pk = 0;
    for (c = 0; c < g_mon_nch; c++) if (g_mon_level[c].mode == MON_BETWEEN) between(m_iq[c]);
    for (c = 0; c < g_mon_nch; c++) if (g_mon_level[c].bin == 0 && g_mon_level[c].mode == MON_FM) { centre(m_iq[c], m_hang[c] != 0); break; }
    for (c = 0; c < g_mon_nch; c++) block_level(m_iq[c], &g_mon_level[c]);
    for (c = 0; c < g_mon_nch; c++) {
        sig[c] = (uint8_t)((g_mon_level[c].mode == MON_FM || g_mon_level[c].mode == MON_PICTURE || g_mon_level[c].mode == MON_BETWEEN) && g_mon_level[c].ratio < (m_hang[c] ? CLOSE_RATIO : OPEN_RATIO) && !is_leak(c));
        if (sig[c] && !m_hang[c]) fresh++;
    }
    for (c = 0; c < g_mon_nch; c++) {
        if (g_mon_level[c].mode == MON_USB || g_mon_level[c].mode == MON_USB_UP) { rx_send(4, m_iq[c], m_block); continue; }
        if (g_mon_level[c].mode == MON_PACKET) { pk_send(m_iq[c], pk++); continue; }
        if (g_mon_level[c].mode == MON_FT8) { rx_send(2, m_iq[c], m_block); continue; }
        if (g_mon_level[c].mode == MON_CW) { rx_send(3, m_iq[c], m_block); continue; }
        if (g_mon_level[c].mode == MON_QPSK) { rx_send(5, m_iq[c], m_block); continue; }
        if (g_mon_level[c].mode == MON_MSK) { rx_send(RX_MSK, m_iq[c], m_block); continue; }
        if (g_mon_level[c].mode == MON_BEACON) { rx_send(RX_WP, m_iq[c], m_block); beacon(c); continue; }
        if (sig[c] && !m_hang[c]) {
            if (fresh >= CROWD) sig[c] = 0;
            else for (k = 0; k < MON_ATAPS - 2; k++) m_fm[m_row[c]][k] = 0;
        }
        was = m_hang[c];
        if (sig[c]) m_hang[c] = g_mon_level[c].mode >= MON_PICTURE ? HOLD : HANG;
        g_mon_level[c].open = sig[c];
        if (m_hang[c]) { demod(c, sig[c]); m_hang[c]--; }
        if (g_mon_level[c].mode == MON_FM) ku_block(m_row[c], c, m_iq[c], m_block, sig[c] && !was, !m_hang[c]);
        if (m_weak[c]) wk_block(m_weak[c] - 1, c, m_iq[c], m_block);
    }
    mon_ssb(m_block);
    m_block++;
}

/* Add |x|^2 and |x|^4 of every step. The limit, 6 dB under full scale, keeps
   640 of the squares inside 64 bits. */
static void band_add(const int16_t *RESTRICT x)
{
    int b;
#ifdef _TMS320C6X
    #pragma MUST_ITERATE(192, 192, 192)
#endif
    for (b = 0; b < MON_M; b++) {
        uint32_t p = (uint32_t)(x[2 * b] * x[2 * b]) + (uint32_t)(x[2 * b + 1] * x[2 * b + 1]);
        if (p > 0x4000000u) p = 0x4000000u;
        m_sum[b].p += p;
        m_sum[b].pp += (uint64_t)p * p;
    }
}

/* Sum of x[b] * x[-b], which stays near 0 unless one is a mirror image. */
static void twin_add(const int16_t *RESTRICT x)
{
    int b;
#ifdef _TMS320C6X
    #pragma MUST_ITERATE(95, 95)
#endif
    for (b = 1; b < MON_HOP; b++) {
        const int16_t *p = x + 2 * b, *q = x + 2 * (MON_M - b);
        m_twin[b].r += (p[1] * q[1] >> 1) - (p[0] * q[0] >> 1);
        m_twin[b].i += (p[1] * q[0] >> 1) + (p[0] * q[1] >> 1);
    }
}

/* A slip gives twins with amplitudes sin(w/2) and cos(w/2), w = 2 pi b / 192, so
   the sum is sin(w) / 2 of the power of both; a real dongle's image gives far
   less. Two unrelated steps have a sum near 0 beside the product of the two. */
static int twin_block(void)
{
    int b, n = 0;
    for (b = 2; b < MON_HOP - 2; b++) {
        /* twin_add() halves, and sees every second sample: 4 in all */
        double r = 4.0 * (double)m_twin[b].r, i = 4.0 * (double)m_twin[b].i, c = r * r + i * i;
        double p = (double)m_sum[b].p, q = (double)m_sum[MON_M - b].p, x = b / (double)MON_HOP;
        double t = x * (1.0 - x) * (p + q);             /* half of sin(w) / 2 */
        m_image[b] = (uint8_t)(c > 0.2 * p * q && c > t * t);
        n += m_image[b];
    }
    for (b = 0; b < MON_HOP; b++) m_twin[b].r = m_twin[b].i = 0;
    return n;
}

/* End of a block: count the steps where a signal with a steady envelope is
   centred: not a neighbour's edge, not a mirror image, not the dongle's own DC. */
static void band_block(void)
{
    static uint8_t on[MON_M];
    int b, d, n = 0, over = 0, twins = twin_block();
    for (b = 0; b < MON_M; b++) {
        g_mon_band[b].power = (uint32_t)(m_sum[b].p / MON_BLK);
        if (b != 0 && g_mon_band[b].power > OVERLOAD) over = 1;
    }
    for (b = 0; b < MON_M; b++) {
        double s = (double)m_sum[b].p;
        uint32_t p = g_mon_band[b].power;
        on[b] = 0;
        if (b != 0 && b != MON_M / 2 && s > 0 && (double)m_sum[b].pp * (256.0 * MON_BLK) < s * s * OPEN_RATIO) {
            on[b] = 1;
            if (g_mon_band[MON_M - b].power / 2u > p) on[b] = 0;
            for (d = 1; d <= 3; d++) {
                uint32_t lo = g_mon_band[at(b - d)].power, hi = g_mon_band[at(b + d)].power;
                if (d > 1) { lo /= 1000u; hi /= 1000u; }
                if (lo > p || hi >= p) on[b] = 0;
            }
        }
        n += on[b];
        m_sum[b].p = m_sum[b].pp = 0;
    }
    if (n > BAND_CROWD) return;
    /* A signal that overloads the dongle has a mirror image in a good stream too. */
    if (!over) {
        if (twins) g_mon_slip = (g_mon_slip & 0xFFFF0000u) | ((g_mon_slip + 1u) & 0xFFFFu);
        else if (n) g_mon_slip += 0x10000u;
    }
    for (b = 0; b < MON_M; b++) {
        if (on[b]) { g_mon_band[b].heard = g_mon_band[b].power; g_mon_band[b].count++; }
    }
}

/* Weighted sum of 16 samples, 192 apart, for each of the 192 FFT inputs.
   Output: imaginary part first, as the complex multiply instruction wants. */
static void fold(const int16_t *RESTRICT x, int16_t *RESTRICT f)
{
    int i, j;
#ifdef _TMS320C6X
    #pragma MUST_ITERATE(192, 192, 192)
    for (i = 0; i < MON_M; i++) {
        const int16_t *RESTRICT p = x + 2 * i;
        const int16_t *RESTRICT h = k_proto + 16 * i;
        int ai = 128, aq = 128;
        #pragma MUST_ITERATE(8, 8, 8)
        #pragma UNROLL(8)
        for (j = 0; j < 8; j++) {
            unsigned a = _amem4_const(p + 4 * MON_M * j);
            unsigned b = _amem4_const(p + 4 * MON_M * j + 2 * MON_M);
            unsigned c = _amem4_const(h + 2 * j);
            ai += _dotp2(_pack2(b, a), c);
            aq += _dotp2(_packh2(b, a), c);
        }
        _amem4(f + 2 * i) = _pack2(ai >> 8, aq >> 8);
    }
#else
    for (i = 0; i < MON_M; i++) {
        int32_t ai = 128, aq = 128;
        for (j = 0; j < 16; j++) {
            ai += x[2 * (i + MON_M * j)] * k_proto[16 * i + j];
            aq += x[2 * (i + MON_M * j) + 1] * k_proto[16 * i + j];
        }
        f[2 * i] = (int16_t)(aq >> 8);
        f[2 * i + 1] = (int16_t)(ai >> 8);
    }
#endif
}

/* One stage of a 192-point Stockham FFT (no bit reversal), halved with
   rounding. Values are imaginary, real. m = 1, 2, 4 ... 32, then last(). */
static void stage(const int16_t *RESTRICT x, int16_t *RESTRICT y, int m)
{
    int t;
#ifdef _TMS320C6X
    const unsigned *RESTRICT in = (const unsigned *)(const void *)x;
    const unsigned *RESTRICT tw = (const unsigned *)(const void *)k_mon_tw;
    unsigned *RESTRICT out = (unsigned *)(void *)y;
    #pragma MUST_ITERATE(96, 96, 96)
    for (t = 0; t < MON_M / 2; t++) {
        int j = t & -m;
        unsigned a = in[t], b = in[t + MON_M / 2];
        out[t + j] = _avg2(a, b);
        out[t + j + m] = _cmpyr1(_avg2(a, _sub2(0, b)), tw[j]);
    }
#else
    for (t = 0; t < MON_M / 2; t++) {
        int j = t & -m, k = t + MON_M / 2, o = 2 * (t + j);
        int32_t di = (x[2 * t] - x[2 * k] + 1) >> 1, dr = (x[2 * t + 1] - x[2 * k + 1] + 1) >> 1;
        int32_t wi = k_mon_tw[2 * j], wr = k_mon_tw[2 * j + 1];
        y[o] = (int16_t)((x[2 * t] + x[2 * k] + 1) >> 1);
        y[o + 1] = (int16_t)((x[2 * t + 1] + x[2 * k + 1] + 1) >> 1);
        y[o + 2 * m] = (int16_t)((dr * wi + di * wr + 0x4000) >> 15);
        y[o + 2 * m + 1] = (int16_t)((dr * wr - di * wi + 0x4000) >> 15);
    }
#endif
}

/* The last stage, of radix 3 (it needs no factors), halved with rounding. */
static void last(const int16_t *RESTRICT x, int16_t *RESTRICT y)
{
    int t;
#ifdef _TMS320C6X
    const unsigned *RESTRICT in = (const unsigned *)(const void *)x;
    unsigned *RESTRICT out = (unsigned *)(void *)y;
    unsigned w = (unsigned)-28378 & 0xFFFFu;            /* -j sin 60, Q15 */
    #pragma MUST_ITERATE(64, 64, 64)
    for (t = 0; t < MON_M / 3; t++) {
        unsigned a = in[t], b = in[t + MON_M / 3], c = in[t + 2 * MON_M / 3];
        unsigned h = _avg2(b, c), e = _cmpyr1(_avg2(b, _sub2(0, c)), w);
        unsigned q = _avg2(a, _sub2(0, h));
        out[t] = _sadd2(_avg2(a, 0), h);
        out[t + MON_M / 3] = _sadd2(q, e);
        out[t + 2 * MON_M / 3] = _ssub2(q, e);
    }
#else
    for (t = 0; t < MON_M / 3; t++) {
        int32_t v[6];
        int i;
        const int16_t *a = x + 2 * t, *b = a + 2 * MON_M / 3, *c = b + 2 * MON_M / 3;
        int32_t di = (b[0] - c[0] + 1) >> 1, dr = (b[1] - c[1] + 1) >> 1;
        int32_t ei = (dr * -28378 + 0x4000) >> 15, er = (di * 28378 + 0x4000) >> 15;
        int32_t hi = (b[0] + c[0] + 1) >> 1, hr = (b[1] + c[1] + 1) >> 1;
        int32_t qi = (a[0] - hi + 1) >> 1, qr = (a[1] - hr + 1) >> 1;
        v[0] = ((a[0] + 1) >> 1) + hi; v[1] = ((a[1] + 1) >> 1) + hr;
        v[2] = qi + ei; v[3] = qr + er; v[4] = qi - ei; v[5] = qr - er;
        for (i = 0; i < 6; i++) {
            y[2 * (t + i / 2 * (MON_M / 3)) + (i & 1)] = (int16_t)(v[i] > 32767 ? 32767 : v[i] < -32768 ? -32768 : v[i]);
        }
    }
#endif
}

void mon_run(const uint8_t *RESTRICT u, int n)
{
    int16_t *RESTRICT d = m_x + HIST;
    int k, c;
    for (k = 0; k < 2 * n; k++) d[k] = (int16_t)(2 * u[k] - 255);
    for (k = 0; k < n; k += MON_HOP) {
        fold(m_x + 2 * k, m_f);
        stage(m_f, m_g, 1);
        stage(m_g, m_f, 2);
        stage(m_f, m_g, 4);
        stage(m_g, m_f, 8);
        stage(m_f, m_g, 16);
        stage(m_g, m_f, 32);
        last(m_f, m_g);
        /* Moving on by half a transform turns the odd channels by 180 degrees. */
        for (c = 0; c < g_mon_nch; c++) {
            int b = at(g_mon_level[c].bin), s = (b & m_odd) ? -1 : 1;
            m_iq[c][2 * m_fill] = (int16_t)(s * m_g[2 * b + 1]);
            m_iq[c][2 * m_fill + 1] = (int16_t)(s * m_g[2 * b]);
            if (g_mon_level[c].mode == MON_BETWEEN) {
                /* The centre moves up by half a step, a quarter of the sample rate: turn this step
                   by -90 degrees a sample and the next one by 90. In phase, as the filter's delay is
                   8 turns of 12.5 kHz. */
                int16_t *o = m_two + 2 * (MON_BTAPS - 1 + m_fill);
                int b2 = at(b + 1), s2 = (b2 & m_odd) ? -1 : 1;
                int i1 = s * m_g[2 * b + 1], q1 = s * m_g[2 * b], i2 = s2 * m_g[2 * b2 + 1], q2 = s2 * m_g[2 * b2];
                switch (m_fill & 3) {
                case 0: o[0] = (int16_t)((i1 + i2) >> 1); o[1] = (int16_t)((q1 + q2) >> 1); break;
                case 1: o[0] = (int16_t)((q1 - q2) >> 1); o[1] = (int16_t)((i2 - i1) >> 1); break;
                case 2: o[0] = (int16_t)((-i1 - i2) >> 1); o[1] = (int16_t)((-q1 - q2) >> 1); break;
                default: o[0] = (int16_t)((q2 - q1) >> 1); o[1] = (int16_t)((i1 - i2) >> 1);
                }
            }
        }
        band_add(m_g);
        if (m_fill & 1) twin_add(m_g);
        m_odd ^= 1;
        if (++m_fill == MON_BLK) { m_fill = 0; band_block(); block(); }
    }
    for (k = 0; k < HIST; k++) m_x[k] = m_x[2 * n + k];
}
