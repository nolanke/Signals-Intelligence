/* MSK144 on 144.360 MHz, on core 3 beside CW and CTCSS: takes the blocks from core 0, looks for
   messages (mk144.c) and passes them on as text. C99, as ft8_lib is. In: the 144.3625 MHz step
   of the filter bank at 25 kS/s. The signal is upper sideband with 1500 Hz in its middle. */
#include <math.h>
#include <string.h>
#include "ftcalls.h"
#include "mk144.h"
#include "platform.h"
#include "rxlink.h"
#include "share.h"
#define PAST  16
#define AGAIN 469                       /* blocks: 12 s, within which the same text is not reported again */
#ifndef _TMS320C6X
rx_block_t g_mk_in[RX_IN];
#endif
static uint32_t k_next, k_block, k_base;  /* k_base: the block with sample 0 */
static mk_stat_t k_stat;
static struct { uint8_t a[10]; uint32_t block; } k_past[PAST];
static int k_n;
static uint32_t k_theirs;               /* kilocycles the others used meanwhile */

/* Takes a block if there is one. */
static int take(void)
{
    static uint32_t b[SHARE_WORDS(rx_block_t) + 1];
    static int16_t iq[2 * RX_BLK];
    const volatile uint32_t *slot = (const volatile uint32_t *)&g_mk_in[(k_next + 1) % RX_IN];
    uint32_t seq = slot[0];
    int i;
    if (!seq || (int32_t)(seq - (k_next + 1)) < 0) return 0;
    for (i = 0; i <= SHARE_WORDS(rx_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, SHARE_WORDS(rx_block_t))) return 0;            /* still being written */
    if (b[0] != k_next + 1 || b[1] != k_block + 1) {                /* some are missing, or a new start */
        k_stat.lost += b[0] - (k_next + 1);
        mk_reset();
        k_base = b[1];
    }
    k_next = b[0];
    k_block = b[1];
    for (i = 0; i < RX_BLK; i++) {
        iq[2 * i] = (int16_t)(b[3 + i] & 0xFFFFu);
        iq[2 * i + 1] = (int16_t)(b[3 + i] >> 16);
    }
    mk_put(iq);
    k_stat.blocks = k_next;
    return 1;
}

/* A search can take longer than the blocks of the other receivers may wait. */
static void breathe(void)
{
    uint32_t t = cycles_now();
    while (cr_poll() || tn_poll()) { }
    k_theirs += (cycles_now() - t) >> 10;
    take();
}

void mk_init(void)
{
    int i;
    for (i = 0; i < RX_IN; i++) g_mk_in[i].seq = 0;
    memset(&k_stat, 0, sizeof k_stat);
    memset(k_past, 0, sizeof k_past);
    k_next = k_base = 0;
    k_block = 0xFFFFFFFFu;
    k_n = 0;
    mk_setup();
    mk_breathe = breathe;
    share_push(&g_mk_stat, &k_stat, SHARE_WORDS(mk_stat_t), 0);
}

static void report(const mk_result_t *r)
{
    static mk_msg_t o;
    char text[4 * FT_TEXT + 1];
    ftx_message_t m;
    ftx_message_offsets_t f;
    uint32_t block = k_base + r->at / 1024u * 5u + r->at % 1024u * 5u / 1024u;     /* 204.8 samples of 8 kS/s to a block */
    int i, i3 = r->a77[9] >> 3 & 7, n3 = (r->a77[8] & 1) << 2 | r->a77[9] >> 6;
    for (i = 0; i < PAST; i++) if (!memcmp(k_past[i].a, r->a77, 10) && k_past[i].block && block - k_past[i].block < AGAIN) return;
    if ((i3 == 0 && (n3 == 1 || n3 == 3 || n3 == 4 || n3 > 5)) || i3 == 3 || i3 > 5) return;       /* not sent in MSK144 */
    memset(text, 0, sizeof text);
    memset(&m, 0, sizeof m);
    memcpy(m.payload, r->a77, 10);
    if (ftx_message_decode(&m, &k_hash, text, &f) != FTX_MESSAGE_RC_OK) return;
    memcpy(k_past[k_n].a, r->a77, 10);
    k_past[k_n].block = block ? block : 1;
    k_n = (k_n + 1) % PAST;
    o.seq = ++k_stat.messages;
    o.block = block;
    o.hz = (int32_t)floorf(r->hz + 0.5f);
    o.snr = (int32_t)floorf(r->snr + 0.5f);
    o.how = (uint32_t)(r->hard | r->sync << 8 | r->frames << 16);
    o.kinds = o.starts = 0;
    for (i = 0; i < 3; i++) {
        o.kinds |= ((uint32_t)f.types[i] & 255u) << (8 * i);
        o.starts |= ((uint32_t)f.offsets[i] & 255u) << (8 * i);
    }
    for (i = 0; i < FT_TEXT; i++) {
        const uint8_t *t = (const uint8_t *)text + 4 * i;
        o.text[i] = t[0] | (uint32_t)t[1] << 8 | (uint32_t)t[2] << 16 | (uint32_t)t[3] << 24;
    }
    share_push(&g_mk_out[(o.seq - 1) % MK_OUT], &o, SHARE_WORDS(mk_msg_t), 0);
}

int mk_poll(void)
{
    mk_result_t r;
    uint32_t t = cycles_now();
    int got;
    k_theirs = 0;
    got = take();
    if (!got) {
        got = mk_look(&r);
        if (got == 2) report(&r);
    }
    if (!got) return 0;
    k_stat.busy += ((cycles_now() - t) >> 10) - k_theirs;
    share_push(&g_mk_stat, &k_stat, SHARE_WORDS(mk_stat_t), 0);
    return 1;
}
