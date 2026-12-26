/* WSPR around 144.4905 MHz, on core 5 beside the 3600 bit/s packet: takes the blocks from core 0,
   looks through each period of 2 minutes (wspr.c) and passes the messages on, still packed. In: the
   144.4875 MHz step of the filter bank at 25 kS/s, which the beacon on 144.482 is in too. Portable C89. */
#include <math.h>
#include "platform.h"
#include "rxlink.h"
#include "share.h"
#include "wspr.h"
#ifndef _TMS320C6X
rx_block_t g_wp_in[RX_IN];
#endif
static uint32_t p_next, p_block, p_start;               /* p_start: block in which the full period began */
static uint32_t p_since, p_theirs;                               /* when busy was last counted; kilocycles the other receiver used since */
static int p_full;
static wp_stat_t p_stat;

/* Takes a block if there is one. */
static int take(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    static int16_t iq[2 * RX_BLK];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_wp_in[(p_next + 1) % RX_IN];
    uint32_t seq = slot[0];
    int i;
    if (!seq || (int32_t)(seq - (p_next + 1)) < 0) return 0;
    for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, SHARE_WORDS(rx_block_t))) return 0;            /* still being written */
    if (b[0] != p_next + 1 || b[1] != p_block + 1) {                /* some are missing, or a new start */
        p_stat.lost += b[0] - (p_next + 1);
        wp_reset();
    }
    p_next = b[0];
    p_block = b[1];
    p_stat.blocks = p_next;
    if (b[2] == RX_NONE) { wp_reset(); return 1; }
    for (i = 0; i < RX_BLK; i++) {
        iq[2 * i] = (int16_t)(b[3 + i] & 0xFFFFu);
        iq[2 * i + 1] = (int16_t)(b[3 + i] >> 16);
    }
    i = wp_put(iq, b[2]);
    if (i > 0) { p_full = 1; p_start = p_block - b[2] / RX_BLK; }
    if (i < 0) p_stat.late++;
    return 1;
}

static void count(void)
{
    uint32_t t = cycles_now();
    p_stat.busy += ((t - p_since) >> 10) - p_theirs;
    p_since = t;
    p_theirs = 0;
}

/* A search takes seconds; blocks may wait 0.2 s. The test does not show if that is too long: its samples wait.
   Live, "lost" in /api/status must stay 0. */
static void breathe(void)
{
    uint32_t t = cycles_now();
    while (qp_poll()) { }
    p_theirs += (cycles_now() - t) >> 10;
    if (!take()) return;
    while (take()) { }                                  /* all, or more come than go */
    count();
    share_push(&g_wp_stat, &p_stat, SHARE_WORDS(wp_stat_t), 0);
}

void wx_init(void)
{
    int i;
    for (i = 0; i < RX_IN; i++) g_wp_in[i].seq = 0;
    p_stat.blocks = p_stat.lost = p_stat.busy = p_stat.messages = 0;
    p_stat.periods = p_stat.late = p_stat.tried = 0;
    p_next = 0;
    p_block = 0xFFFFFFFFu;
    p_full = 0;
    wp_setup();
    wp_breathe = breathe;
    share_push(&g_wp_stat, &p_stat, SHARE_WORDS(wp_stat_t), 0);
}

static int32_t whole(float v) { return (int32_t)floor(v + 0.5f); }

int wx_poll(void)
{
    static wp_result_t r[WP_MAX];
    static wp_msg_t o;
    int i, n, got;
    uint32_t start;
    p_since = cycles_now();
    p_theirs = 0;
    got = take();
    if (p_full) {
        p_full = 0;
        start = p_start;
        n = wp_look(r);
        for (i = 0; i < n; i++) {
            o.seq = ++p_stat.messages;
            o.block = start;
            o.hz10 = whole(r[i].hz * 10);
            o.drift10 = whole(r[i].drift * 10);
            o.snr = whole(r[i].snr);
            o.ms = r[i].ms;
            o.a[0] = (uint32_t)r[i].a[0] << 24 | (uint32_t)r[i].a[1] << 16 | (uint32_t)r[i].a[2] << 8 | r[i].a[3];
            o.a[1] = (uint32_t)r[i].a[4] << 24 | (uint32_t)r[i].a[5] << 16 | (uint32_t)r[i].a[6] << 8;
            share_push(&g_wp_out[(o.seq - 1) % WP_OUT], &o, SHARE_WORDS(wp_msg_t), 0);
        }
        p_stat.tried = (uint32_t)g_wp_tried;
        p_stat.periods++;
        got = 1;
    }
    if (!got) return 0;
    count();
    share_push(&g_wp_stat, &p_stat, SHARE_WORDS(wp_stat_t), 0);
    return 1;
}
