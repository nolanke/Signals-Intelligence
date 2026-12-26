/* See netapp.h. Portable: also runs in tests/net_host.c on the PC. */
#include "netapp.h"
#include "aprs.h"
#include "ddc.h"
#include "keyup.h"
#include "monitor.h"
#include "packet.h"
#include "rxlink.h"
#include "share.h"
#include "weak.h"

#define BLK  768                /* complex samples per receiver block */
#define HIST (APRS_TAPS - 1)
#define KEEP 64                 /* frames kept for the PC to fetch */

#ifdef _TMS320C6X
#pragma DATA_ALIGN(a_x, 8)
#endif
static int16_t a_x[2 * (HIST + BLK)];
static int16_t a_y[2 * (BLK / APRS_DECIM)];
static int16_t a_audio[BLK / APRS_DECIM];
static int32_t a_soft[BLK / APRS_DECIM];
static aprs_frame_t a_new[APRS_MAXFRAMES], a_keep[KEEP];
static aprs_t a_rx;
static ddc_t a_ddc;
static int a_fill, a_mode, a_gain, a_open;
static uint32_t a_next, a_session, a_frames, a_samples, h_iq, h_audio, h_soft;
uint32_t g_app_ext[4];

static uint32_t get32(const uint8_t *p)
{
    return p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

static uint32_t fnv(uint32_t h, uint32_t v) { return (h ^ v) * 16777619u; }

static void start(uint32_t session, uint32_t mode)
{
    int i;
    aprs_init(&a_rx, a_new);
    ddc_init(&a_ddc);
    mon_init();
    rx_phase(RX_NONE);
    for (i = 0; i < 2 * HIST; i++) a_x[i] = 0;
    a_fill = 0;
    a_mode = (int)(mode & 255u);
    a_gain = (int)((mode >> 8) & 15u);
    a_session = session;
    a_next = a_frames = a_samples = 0;
    h_iq = h_audio = h_soft = 2166136261u;
    a_open = 1;
}

/* Decode the samples waiting in a_x; up to two stay if not a multiple of 3. */
static void decode(void)
{
    int n = a_fill - a_fill % APRS_DECIM, m = n / APRS_DECIM, k;
    uint32_t i;
    if (!n) return;
    aprs_fir_decim(a_x, a_y, n, a_gain);
    aprs_fm_disc(&a_rx, a_y, a_audio, m);
    aprs_afsk(&a_rx, a_audio, a_soft, m);
    aprs_bits(&a_rx, a_soft, m);
    for (k = 0; k < m; k++) {
        h_audio = fnv(h_audio, (uint16_t)a_audio[k]);
        h_soft = fnv(h_soft, (uint32_t)a_soft[k]);
    }
    for (i = 0; i < a_rx.nframes && i < APRS_MAXFRAMES; i++) a_keep[a_frames++ % KEEP] = a_new[i];
    a_rx.nframes = 0;
    a_fill -= n;
    for (k = 0; k < 2 * (HIST + a_fill); k++) a_x[k] = a_x[2 * n + k];
}

static void push(const int16_t *s, int n)
{
    int k;
    a_samples += (uint32_t)n;
    for (k = 0; k < n; k++) {
        int16_t *d = a_x + 2 * (HIST + a_fill);
        d[0] = s[2 * k];
        d[1] = s[2 * k + 1];
        h_iq = fnv(h_iq, (uint16_t)d[0] | ((uint32_t)(uint16_t)d[1] << 16));
        if (++a_fill == BLK) decode();
    }
}

static int samples(const uint8_t *p, uint32_t len)
{
    static int16_t t[2 * 368];
    int n, k;
    if (a_mode == 2) {
        n = (int)(len / 2);
        if (!n || (len & 1u) || n > MON_MAX || n % MON_HOP) return 0;
        mon_run(p, n);
        a_samples += (uint32_t)n;
        return 1;
    }
    if (a_mode == 1) {
        n = (int)(len / 2);
        if (!n || (len & 1u) || n > DDC_MAX || n % DDC_DECIM) return 0;
        n = ddc_run(&a_ddc, p, n, t);
    } else {
        n = (int)(len / 4);
        if (!n || (len & 3u) || n > 368) return 0;
        for (k = 0; k < 2 * n; k++) t[k] = (int16_t)(p[2 * k] | ((uint32_t)p[2 * k + 1] << 8));
    }
    push(t, n);
    return 1;
}

void app_init(void) { pk_init(); rx_link_init(); start(0, 0); a_open = 0; }

/* Answer 12 or 13: counters (the 4th: messages so far), then message a if it is
   there and complete. Words without the sum. */
static uint32_t record(uint8_t *out, uint32_t a, const void *stat, int nstat, const void *msg, int nmsg)
{
    uint32_t s[16];
    const uint32_t *m = (const uint32_t *)msg;
    int i;
    for (i = 0; i <= nstat; i++) s[i] = ((const volatile uint32_t *)stat)[i];
    if (!share_ok(s, nstat)) return 0;
    put32(out + 8, a);
    for (i = 0; i < nstat; i++) put32(out + 16 + 4 * i, s[i]);
    if (a >= s[3] || !share_ok(msg, nmsg) || m[0] != a + 1) return 16 + 4 * (uint32_t)nstat;
    for (i = 1; i < nmsg; i++) put32(out + 12 + 4 * (nstat + i), m[i]);
    return 12 + 4 * (uint32_t)(nstat + nmsg);
}

uint32_t app_udp(const uint8_t *data, uint32_t len, uint8_t *out)
{
    uint32_t type, a, b, w[APP_STATUS_WORDS], i;
    if (len < 16 || get32(data) != APP_MAGIC) return 0;
    type = get32(data + 4);
    a = get32(data + 8);
    b = get32(data + 12);

    if (type == 1) {
        if ((b & 255u) > 2u) return 0;
        start(a, b);
    } else if (type == 2) {
        if (!a_open || b != a_session) return 0;
        if (a == a_next) {
            if (!samples(data + 16, len - 16)) return 0;
            if (++a_next % 8u) return 0;
        }
    } else if (type == 3) {
        if (b != a_session) return 0;
        decode();
    } else if (type == 4) {
        const aprs_frame_t *f = &a_keep[a % KEEP];
        if (a >= a_frames || a_frames - a > KEEP) return 0;
        put32(out, APP_MAGIC); put32(out + 4, 0x84u); put32(out + 8, a);
        put32(out + 12, f->len); put32(out + 16, f->at);
        for (i = 0; i < f->len; i++) out[20 + i] = f->data[i];
        return 20 + f->len;
    } else if (type >= 5 && type <= 20) {
        if (a_mode != 2 || b != a_session) return 0;
        if (type == 5) {
            int8_t list[2 * MON_CH];
            if (a > MON_CH || len != 16 + 2 * a) return 0;
            for (i = 0; i < 2 * a; i++) list[i] = (int8_t)data[16 + i];
            if (!mon_channels(list, (int)a)) return 0;
        } else if (type == 10) {
            rx_phase(a);
        } else {
            put32(out, APP_MAGIC); put32(out + 4, type + 0x80u); put32(out + 12, 0);
            if (type == 6) {
                const mon_audio_t *m = &g_mon_ring[a % MON_RING];
                if (a >= g_mon_count || g_mon_count - a > MON_RING) return 0;
                put32(out + 8, a); put32(out + 16, m->ch); put32(out + 20, m->block); put32(out + 24, m->power);
                for (i = 0; i < MON_AUDIO; i++) {
                    out[28 + 2 * i] = (uint8_t)m->pcm[i];
                    out[29 + 2 * i] = (uint8_t)((uint16_t)m->pcm[i] >> 8);
                }
                return 28 + 2 * MON_AUDIO;
            }
            if (type == 11) {
                uint32_t half = a & 0x1FFFFFFFu, n;
                if (len != 16 + 2 * RX_BLK) return 0;
                n = rx_inject(a >> 29 == 7u ? RX_WP : a >> 30 == 3u ? 5 : a >> 31 ? 3 : a >> 30 ? 4 : a >> 29 ? RX_MSK : 2, half, data + 16);
                put32(out + 8, n);
                if (a >> 30 == 1u && n == half + 1 && (half & 1u)) mon_ssb(half / 2);
                return 16;
            }
            if (type == 12) return record(out, a, &g_ft_stat, SHARE_WORDS(ft_stat_t), &g_ft_out[a % FT_OUT], SHARE_WORDS(ft_msg_t));
            if (type == 13) return record(out, a, &g_cr_stat, SHARE_WORDS(cr_stat_t), &g_cr_out[a % CR_OUT], SHARE_WORDS(cr_msg_t));
            if (type == 17) return record(out, a, &g_mk_stat, SHARE_WORDS(mk_stat_t), &g_mk_out[a % MK_OUT], SHARE_WORDS(mk_msg_t));
            if (type == 18) return record(out, a, &g_wp_stat, SHARE_WORDS(wp_stat_t), &g_wp_out[a % WP_OUT], SHARE_WORDS(wp_msg_t));
            if (type == 16) return record(out, a, &g_tn_stat, SHARE_WORDS(tn_stat_t), &g_tn_out[a % TN_OUT], SHARE_WORDS(tn_msg_t));
            if (type == 15) return record(out, a, &g_qp_stat, SHARE_WORDS(qp_stat_t), &g_qp_out[a % QP_OUT], SHARE_WORDS(qp_msg_t));
            if (type == 14) {
                uint32_t s[5];
                for (i = 0; i < 5; i++) s[i] = ((const volatile uint32_t *)&g_sb_stat)[i];
                if (!share_ok(s, 4)) return 0;
                put32(out + 8, 0); put32(out + 12, g_mon_late);
                for (i = 0; i < 4; i++) put32(out + 16 + 4 * i, s[i]);
                return 32;
            }
            if (type == 19) {
                const ku_part_t *p = &g_ku_ring[a % KU_RING];
                put32(out + 8, a); put32(out + 16, g_ku_count);
                if (a >= g_ku_count || g_ku_count - a > KU_RING) return 20;
                put32(out + 20, p->block); put32(out + 24, p->what);
                for (i = 0; i < KU_BLK / 2; i++) put32(out + 28 + 4 * i, p->iq[i]);
                return 28 + 2 * KU_BLK;
            }
            if (type == 20) {
                const wk_spec_t *p = &g_wk_ring[a % WK_RING];
                put32(out + 8, a); put32(out + 16, g_wk_count);
                if (a >= g_wk_count || g_wk_count - a > WK_RING) return 20;
                put32(out + 20, p->block); put32(out + 24, p->ch);
                for (i = 0; i < WK_BINS / 4; i++) put32(out + 28 + 4 * i, p->lev[i]);
                return 28 + WK_BINS;
            }
            if (type == 9) {
                const pk_frame_t *f = &g_pk_out[a % PK_OUT];
                uint32_t s[6];
                for (i = 0; i < 6; i++) s[i] = ((const volatile uint32_t *)&g_pk_stat)[i];
                if (!share_ok(s, 5)) return 0;             /* being written: the PC asks again */
                put32(out + 8, a); put32(out + 12, s[4]);
                for (i = 0; i < 4; i++) put32(out + 16 + 4 * i, s[i]);
                if (a >= s[4] || !share_ok(f, (int)(sizeof *f / 4) - 1) || f->seq != a + 1) return 32;
                put32(out + 32, f->block); put32(out + 36, f->len); put32(out + 40, f->rx);
                for (i = 0; i < f->len; i++) out[44 + i] = (uint8_t)(f->data[i / 4] >> (8 * (i & 3)));
                return 44 + f->len;
            }
            if (type == 8) {
                uint32_t half = MON_M / 2;
                if (a > 1) return 0;
                put32(out + 8, a);
                for (i = 0; i < half; i++) {
                    const mon_band_t *m = &g_mon_band[a * half + i];
                    put32(out + 16 + 10 * i, m->power); put32(out + 20 + 10 * i, m->heard);
                    out[24 + 10 * i] = (uint8_t)m->count; out[25 + 10 * i] = (uint8_t)(m->count >> 8);
                }
                return 16 + 10 * half;
            }
            put32(out + 8, (uint32_t)g_mon_nch); put32(out + 12, g_mon_slip);
            for (i = 0; i < (uint32_t)g_mon_nch; i++) {
                const mon_level_t *l = &g_mon_level[i];
                put32(out + 16 + 8 * i, l->power);
                out[20 + 8 * i] = (uint8_t)l->ratio; out[21 + 8 * i] = (uint8_t)(l->ratio >> 8);
                out[22 + 8 * i] = l->open; out[23 + 8 * i] = (uint8_t)l->bin;
            }
            return 16 + 8 * (uint32_t)g_mon_nch;
        }
    } else if (type != 0) return 0;

    w[0] = APP_MAGIC; w[1] = type + 0x80u; w[2] = a_next; w[3] = a_mode == 2 ? g_mon_count : a_frames;
    w[4] = a_session; w[5] = a_samples; w[6] = a_rx.crc_errors;
    w[7] = h_iq; w[8] = a_mode == 2 ? g_mon_hash : h_audio; w[9] = h_soft;
    for (i = 0; i < 4; i++) w[10 + i] = g_app_ext[i];
    for (i = 0; i < APP_STATUS_WORDS; i++) put32(out + 4 * i, w[i]);
    return 4 * APP_STATUS_WORDS;
}
