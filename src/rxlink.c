/* Core 0's side of rxlink.h. */
#include "rxlink.h"
#include "share.h"
#ifndef _TMS320C6X
ft_msg_t g_ft_out[FT_OUT];
cr_msg_t g_cr_out[CR_OUT];
ft_stat_t g_ft_stat;
cr_stat_t g_cr_stat;
sb_out_t g_sb_out[SB_OUT];
sb_stat_t g_sb_stat;
qp_msg_t g_qp_out[QP_OUT];
qp_stat_t g_qp_stat;
mk_msg_t g_mk_out[MK_OUT];
mk_stat_t g_mk_stat;
tn_msg_t g_tn_out[TN_OUT];
tn_stat_t g_tn_stat;
wp_msg_t g_wp_out[WP_OUT];
wp_stat_t g_wp_stat;
#endif
static rx_block_t l_b;
static uint32_t l_sent[6], l_half[6], l_phase, l_up, l_tone;

void rx_link_init(void)
{
    static const ft_stat_t k_ft = { 0, 0, 0, 0, 0, 0, 0, 0, 0 };
    static const cr_stat_t k_cr = { 0, 0, 0, 0, 0, 0 };
    static const sb_stat_t k_sb = { 0, 0, 0, 0, 0 };
    static const qp_stat_t k_qp = { 0, 0, 0, 0, 0, 0, 0 };
    static const tn_stat_t k_tn = { 0, 0, 0, 0, 0 };
    static const mk_stat_t k_mk = { 0, 0, 0, 0, 0 };
    static const wp_stat_t k_wp = { 0, 0, 0, 0, 0, 0, 0, 0 };
    int i;
    for (i = 0; i < WP_OUT; i++) g_wp_out[i].seq = 0;
    share_push(&g_wp_stat, &k_wp, SHARE_WORDS(wp_stat_t), 0);
    for (i = 0; i < MK_OUT; i++) g_mk_out[i].seq = 0;
    share_push(&g_mk_stat, &k_mk, SHARE_WORDS(mk_stat_t), 0);
    for (i = 0; i < TN_OUT; i++) g_tn_out[i].seq = 0;
    share_push(&g_tn_stat, &k_tn, SHARE_WORDS(tn_stat_t), 0);
    for (i = 0; i < FT_OUT; i++) g_ft_out[i].seq = 0;
    for (i = 0; i < CR_OUT; i++) g_cr_out[i].seq = 0;
    for (i = 0; i < QP_OUT; i++) g_qp_out[i].seq = 0;
    share_push(&g_ft_stat, &k_ft, SHARE_WORDS(ft_stat_t), 0);
    share_push(&g_cr_stat, &k_cr, SHARE_WORDS(cr_stat_t), 0);
    share_push(&g_sb_stat, &k_sb, SHARE_WORDS(sb_stat_t), 0);
    share_push(&g_qp_stat, &k_qp, SHARE_WORDS(qp_stat_t), 0);
    sb_clear();
    for (i = 0; i < 6; i++) l_sent[i] = 0;
    rx_phase(RX_NONE);
}

void rx_phase(uint32_t pos)
{
    int i;
    l_phase = pos < RX_LONG ? pos : RX_NONE;
    for (i = 0; i < 6; i++) l_half[i] = 0;
}

void rx_up(int up) { l_up = up ? 1u : 0u; }

void sb_clear(void)
{
    int i;
    for (i = 0; i < SB_OUT; i++) g_sb_out[i].block = 0xFFFFFFFFu;
}

int sb_take(uint32_t block, uint32_t *w)
{
    const volatile uint32_t *p = (const volatile uint32_t *)&g_sb_out[block % SB_OUT];
    int i, n = SHARE_WORDS(sb_out_t);
    for (i = 0; i < n; i++) w[i] = p[i];
    return w[1] == block && share_ok((const void *)p, n);
}

static void go(int core, uint32_t block)
{
    uint32_t n = ++l_sent[core - 2];
    rx_block_t *in = core == 2 ? g_ft_in : core == 3 ? g_cr_in : core == 4 ? g_sb_in : core == 5 ? g_qp_in : core == RX_MSK ? g_mk_in : g_wp_in;
    l_b.seq = n;
    l_b.block = block;
    /* 46875 blocks are exactly 20 minutes. */
    l_b.pos = l_phase == RX_NONE ? RX_NONE : (block % 46875u * RX_BLK + l_phase) % (core == RX_WP ? RX_LONG : RX_SLOT);
    if (core == 4) l_b.pos = l_up;
    share_push(&in[n % RX_IN], &l_b, SHARE_WORDS(rx_block_t), core == RX_MSK ? 3 : core == RX_WP ? 5 : core);
}

void rx_send(int core, const int16_t *iq, uint32_t block)
{
    int i;
    for (i = 0; i < RX_BLK; i++) l_b.iq[i] = (uint32_t)(uint16_t)iq[2 * i] | (uint32_t)(uint16_t)iq[2 * i + 1] << 16;
    go(core, block);
}

void tn_send(void *audio)
{
    uint32_t *w = (uint32_t *)audio, power = w[2];
    w[2] = ++l_tone;
    share_push(&g_tn_in[l_tone % TN_IN], w, SHARE_WORDS(tn_block_t), 3);
    w[2] = power;
}

uint32_t rx_inject(int core, uint32_t half, const uint8_t *p)
{
    uint32_t *d = l_b.iq + (half & 1u) * (RX_BLK / 2), *want = &l_half[core - 2];
    uint32_t done = core == 2 ? g_ft_stat.blocks : core == 3 ? g_cr_stat.blocks : core == 4 ? g_sb_stat.blocks : core == 5 ? g_qp_stat.blocks : core == RX_MSK ? g_mk_stat.blocks : g_wp_stat.blocks;
    int i;
    if (half != *want || l_sent[core - 2] - done >= (core == 4 ? 2u : RX_IN - 2u)) return *want;
    for (i = 0; i < RX_BLK / 2; i++, p += 4) d[i] = p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
    if (half & 1u) go(core, half / 2u);
    return ++*want;
}
