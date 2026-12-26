/* See keyup.h. */
#include "keyup.h"

/* 110 KB in the shared RAM, for which core 0 has no room: link/c6472.cmd. Only core 0 uses it. */
#ifdef _TMS320C6X
#pragma DATA_SECTION(k_ring, ".shared")
#pragma DATA_SECTION(k_old, ".shared")
#endif
static ku_part_t k_ring[KU_RING], k_old[KU_ROWS];
static uint8_t k_have[KU_ROWS], k_part[KU_ROWS];        /* k_old is filled; next part to keep, 0: none */
ku_part_t *const g_ku_ring = k_ring;
uint32_t g_ku_count;

void ku_init(void)
{
    int i;
    for (i = 0; i < KU_ROWS; i++) k_have[i] = k_part[i] = 0;
    g_ku_count = 0;
}

static void pack(ku_part_t *RESTRICT p, const int16_t *RESTRICT iq, uint32_t block, uint32_t what)
{
    int32_t top = 0, half;
    int k, sh = 0;
    for (k = 0; k < 2 * KU_BLK; k++) {
        int32_t v = iq[k] < 0 ? -iq[k] : iq[k];
        if (v > top) top = v;
    }
    while (top + (1 << sh >> 1) >= 128 << sh) sh++;
    half = 1 << sh >> 1;
    for (k = 0; k < KU_BLK / 2; k++) {
        uint32_t a = (uint32_t)((iq[4 * k] + half) >> sh) & 255u, b = (uint32_t)((iq[4 * k + 1] + half) >> sh) & 255u;
        uint32_t c = (uint32_t)((iq[4 * k + 2] + half) >> sh) & 255u, d = (uint32_t)((iq[4 * k + 3] + half) >> sh) & 255u;
        p->iq[k] = a | b << 8 | c << 16 | d << 24;
    }
    p->block = block;
    p->what = what | (uint32_t)sh << 16;
}

void ku_block(int row, int ch, const int16_t *RESTRICT iq, uint32_t block, int opened, int shut)
{
    if (opened) {
        if (k_have[row] && k_old[row].block + 1u == block) {
            ku_part_t *p = &k_ring[g_ku_count++ % KU_RING];
            int k;
            for (k = 0; k < KU_BLK / 2; k++) p->iq[k] = k_old[row].iq[k];
            p->block = k_old[row].block;
            p->what = k_old[row].what;
        }
        k_part[row] = 1;
    }
    if (k_part[row]) {
        pack(&k_ring[g_ku_count++ % KU_RING], iq, block, (uint32_t)ch | (uint32_t)k_part[row] << 8);
        if (++k_part[row] == KU_PARTS) k_part[row] = 0;
    }
    k_have[row] = (uint8_t)shut;
    if (shut) pack(&k_old[row], iq, block, (uint32_t)ch);
}
