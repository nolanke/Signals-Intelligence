/* See packet.h. */
#include "packet.h"
#include "packet_tables.h"
#include "platform.h"
#include "share.h"

#define HALF (PK_BLK / 2)
#define KEEP 16                 /* packets remembered, not to report one twice */
#define SAME (40 * PK_CH)       /* blocks: 1 s */
#define WORDS(t) SHARE_WORDS(t)

pk_frame_t g_pk_out[PK_OUT];
pk_stat_t g_pk_stat;
static volatile pk_block_t p_in[PK_IN];
static uint32_t p_sent, p_next;
static aprs_t p_rx[PK_CH][PK_RX];
static int16_t p_old[PK_CH][2 * PK_IF];         /* the last samples of the block before */
static int32_t p_dc[PK_CH];             /* mean of the audio x 128 */
/* The shortest packet lasts 113 ms, so at most one can end in a 25.6 ms block. */
static aprs_frame_t p_got[PK_RX][2];
static struct { uint32_t block, len, crc, ch; } p_past[KEEP];
static pk_stat_t p_stat;

void pk_init(void)
{
    int i, c;
    for (i = 0; i < PK_IN; i++) p_in[i].seq = 0;
    for (i = 0; i < PK_OUT; i++) g_pk_out[i].seq = 0;
    for (i = 0; i < KEEP; i++) p_past[i].len = 0;
    p_sent = p_next = 0;
    p_stat.blocks = p_stat.lost = p_stat.crc_errors = p_stat.busy = p_stat.frames = 0;
    share_push(&g_pk_stat, &p_stat, WORDS(pk_stat_t), 0);
    for (c = 0; c < PK_CH; c++) {
        for (i = 0; i < PK_RX; i++) {
            aprs_init(&p_rx[c][i], p_got[i]);
            aprs_rate_12500(&p_rx[c][i]);
            /* Samples of each tone. A little over the 10.4 of one bit is best on weak real packets
               (2026-12-25): with 10, none of three identifications on 144.950 came through more noise. */
            p_rx[c][i].win = 13;
        }
        p_rx[c][1].twist = 2;                   /* 1200 Hz tone sent weaker, 6 dB */
        p_rx[c][2].twist = -2;                  /* 2200 Hz tone sent weaker, 6 dB */
        p_dc[c] = 0;
    }
}

void pk_send(const int16_t *iq, int ch)
{
    static pk_block_t b;
    int i;
    b.seq = ++p_sent;
    b.ch = (uint32_t)ch;
    for (i = 0; i < PK_BLK; i++) b.iq[i] = (uint32_t)(uint16_t)iq[2 * i] | (uint32_t)(uint16_t)iq[2 * i + 1] << 16;
    share_push((void *)&p_in[b.seq % PK_IN], &b, WORDS(pk_block_t), 1);
}

static void report(const aprs_frame_t *f, uint32_t block, int rx, uint32_t ch)
{
    static pk_frame_t o;
    uint32_t crc = aprs_crc16(f->data, f->len), i;
    for (i = 0; i < KEEP; i++) {
        if (p_past[i].len == f->len && p_past[i].crc == crc && p_past[i].ch == ch && block - p_past[i].block < SAME) return;
    }
    i = p_stat.frames % KEEP;
    p_past[i].block = block; p_past[i].len = f->len; p_past[i].crc = crc; p_past[i].ch = ch;
    for (i = 0; i < PK_WORDS; i++) o.data[i] = 0;
    for (i = 0; i < f->len; i++) o.data[i / 4] |= (uint32_t)f->data[i] << (8 * (i & 3));
    o.seq = ++p_stat.frames;
    o.block = block;
    o.len = f->len;
    o.rx = (uint32_t)rx | ch << 8;
    share_push(&g_pk_out[(o.seq - 1) % PK_OUT], &o, WORDS(pk_frame_t), 0);
}

int pk_poll(void)
{
    static uint32_t b[WORDS(pk_block_t) + 1];
    static int16_t all[2 * (PK_IF + PK_BLK)], a[PK_BLK], h[HALF];
    static int32_t d[HALF];
    const volatile uint32_t *slot = (const volatile uint32_t *)&p_in[(p_next + 1) % PK_IN];
    uint32_t t, seq = slot[0], k, ch;
    int32_t dc;
    aprs_t *rx;
    int16_t *x;
    int i, r, j;
    if ((int32_t)(seq - (p_next + 1)) < 0 || seq == 0) return 0;
    for (i = 0; i <= WORDS(pk_block_t); i++) b[i] = slot[i];
    if (!share_ok(b, WORDS(pk_block_t))) return 0;     /* still being written */
    t = cycles_now();
    p_stat.lost += b[0] - (p_next + 1);
    p_next = b[0];
    ch = b[1] % PK_CH;
    rx = p_rx[ch];
    x = all + 2 * PK_IF;
    for (i = 0; i < PK_BLK; i++) {
        x[2 * i] = (int16_t)(b[2 + i] & 0xFFFFu);
        x[2 * i + 1] = (int16_t)(b[2 + i] >> 16);
    }
    /* Core 0 sends 17 kHz; less noise lets the discriminator work about 2 dB further down. */
    for (i = 0; i < 2 * PK_IF; i++) {
        all[i] = p_old[ch][i];
        p_old[ch][i] = x[2 * (PK_BLK - PK_IF) + i];
    }
    if (ch != PK_WIDE) {                                /* in place: written 1 sample behind what is read */
        for (i = 0; i < PK_BLK; i++) {
            const int16_t *p = all + 2 * i + 2;
            int32_t si = 1 << 14, sq = 1 << 14;
            for (j = 0; j < PK_IF; j++) {
                si += p[2 * j] * k_pk_if[j];
                sq += p[2 * j + 1] * k_pk_if[j];
            }
            si >>= 15;
            sq >>= 15;
            all[2 * i] = (int16_t)(si > 32767 ? 32767 : si < -32768 ? -32768 : si);
            all[2 * i + 1] = (int16_t)(sq > 32767 ? 32767 : sq < -32768 ? -32768 : sq);
        }
        x = all;
    }
    aprs_fm_disc(&rx[0], x, a, PK_BLK);
    /* A station off frequency, or Doppler (3.4 kHz for the ISS), is a steady offset
       here. Take the mean away: 5 ms, below 30 Hz. */
    for (i = 0, dc = p_dc[ch]; i < PK_BLK; i++) {
        int32_t v = a[i] - (dc >> 7);
        dc += v;
        a[i] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
    }
    p_dc[ch] = dc;
    /* 25 to 12.5 kS/s: the mean of two is enough of a filter for 2200 Hz. */
    for (i = 0; i < HALF; i++) h[i] = (int16_t)((a[2 * i] + a[2 * i + 1]) >> 1);
    for (r = 0; r < PK_RX; r++) {
        aprs_afsk(&rx[r], h, d, HALF);
        aprs_bits(&rx[r], d, HALF);
        for (k = 0; k < rx[r].nframes && k < 2; k++) report(&p_got[r][k], p_next, r, ch);
        rx[r].nframes = 0;
    }
    for (p_stat.crc_errors = 0, i = 0; i < PK_CH; i++) p_stat.crc_errors += p_rx[i][0].crc_errors;
    p_stat.blocks++;
    p_stat.busy += (cycles_now() - t) >> 10;
    share_push(&g_pk_stat, &p_stat, WORDS(pk_stat_t), 0);
    return 1;
}
