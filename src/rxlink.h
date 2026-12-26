/* What passes between core 0 (Ethernet, filter bank) and the cores that run
   their own programs: core 2, FT8 on 144.174 MHz (ft8_main.c), core 3, CW on
   144.050 MHz (cwrx_main.c), core 4, SSB on 144.300 MHz (ssb_main.c), and core 5, 3600 bit/s
   packet on 144.950 MHz (qpsk_main.c). The images differ, so the shared records are at
   fixed addresses that link/c6472.cmd and link/c6472_rx.cmd leave free. */
#ifndef RXLINK_H
#define RXLINK_H
#include <stdint.h>
#define RX_BLK  640                     /* complex samples at 25 kS/s, MON_BLK */
#define RX_IN   8                       /* blocks on the way */
#define FT_OUT  32                      /* messages kept for the PC */
#define RX_SLOT 375000u                 /* samples in 15 s */
#define RX_LONG 3000000u                /* and in 2 minutes */
#define RX_NONE 0xFFFFFFFFu             /* position in the slot not known */
#define FT_TEXT 9                       /* words: 36 characters */

/* pos: core 2, place in the 15 s; RX_WP, place in the 2 minutes; core 4, 1 if the channel is 5 kHz above the step */
typedef struct { uint32_t seq, block, pos, iq[RX_BLK], sum; } rx_block_t;
typedef struct {
    uint32_t seq;                       /* 1 for the first message */
    uint32_t block;                     /* the one in which the 15 s began */
    int32_t dt;                         /* ms late */
    uint32_t hz8;                       /* lowest tone above 144.174 MHz, 1/8 Hz */
    int32_t snr;                        /* dB in 2500 Hz */
    uint32_t kinds, starts;             /* of 3 fields, 8 bits each: ftx_field_t, place in text or 255 */
    uint32_t text[FT_TEXT];
    uint32_t sum;
} ft_msg_t;
typedef struct {
    uint32_t blocks, lost, busy;        /* busy: kilocycles */
    uint32_t messages, slots;           /* reported; 15 s periods decoded */
    uint32_t work, late, other;         /* kilocycles for the last period; periods cut
                                           short; messages of a kind not understood */
    uint32_t sum;
} ft_stat_t;

#define CR_OUT  8
#define CR_TEXT 32                      /* words: 128 characters */
typedef struct {
    uint32_t seq, block;                /* block in which it began */
    int32_t hz;                         /* from 144.050 MHz */
    int32_t snr;                        /* dB in 500 Hz */
    uint32_t wpm, ms;                   /* speed; length */
    uint32_t more;                      /* 1: the next message with this hz goes on from here */
    uint32_t text[CR_TEXT];
    uint32_t sum;
} cr_msg_t;
typedef struct {
    uint32_t blocks, lost, busy, messages;
    uint32_t carriers;                  /* signals left alone: a key down for 2 s */
    uint32_t sum;
} cr_stat_t;

#define SB_OUT   6
#define SB_LOOK  240                    /* blocks core 4 looks ahead: 6.1 s */
#define SB_AFTER (SB_LOOK + 3)          /* blocks after which core 0 takes the audio */
#define SB_ZERO  104                    /* tuning 0; steps of 10 Hz */
typedef struct {                        /* the first three as in mon_audio_t */
    uint32_t form;                      /* 65536 * shift, + 2^23 if the tuning is sure, + 2^24 * tuning */
    uint32_t block, power;
    uint32_t pcm[RX_BLK / 4];           /* 320 samples of 16 bits */
    uint32_t sum;
} sb_out_t;
typedef struct { uint32_t blocks, lost, busy, tune, sum; } sb_stat_t;

#define QP_OUT 8                        /* packets kept for the PC */
#define QP_MAX 1040                     /* bytes of an AX.25 frame without FCS: 16 + 1023 */
typedef struct {
    uint32_t seq, block;                /* block in which it began */
    uint32_t len;                       /* bytes */
    uint32_t how;                       /* receiver + 256 * bytes repaired + 65536 if the CRC was right */
    uint32_t data[QP_MAX / 4];
    uint32_t sum;
} qp_msg_t;
typedef struct {
    uint32_t blocks, lost, busy, messages;
    uint32_t syncs, bad;                /* of the first receiver: sync words, also false ones; packets
                                           with a good header that could not be repaired */
    uint32_t sum;
} qp_stat_t;

/* CTCSS, also on core 3 (tone.c): the audio of every open FM channel */
#define TN_IN  6
#define TN_OUT 8
#define TN_PCM 320                      /* samples at 12.5 kS/s, MON_AUDIO */
typedef struct { uint32_t ch, block, seq, pcm[TN_PCM / 2], sum; } tn_block_t;   /* as mon_audio_t, with seq in place of the power */
typedef struct {
    uint32_t seq, block;                /* block in which it was sure */
    uint32_t ch, tone;                  /* channel index; standard tone, 1/10 Hz, or up to 4: digital voice, see digital.h, or: */
    uint32_t chz, dev;                  /* as measured, 1/100 Hz; deviation, Hz */
    uint32_t sum;
} tn_msg_t;
#define TN_DTMF  10                     /* + 0 to 15: a digit, 0123456789ABCD*# */
#define TN_BURST 17500                  /* the 1750 Hz tone */
#define TN_DCS   32768                  /* + the code, see calls.h */
typedef struct { uint32_t blocks, lost, busy, messages, sum; } tn_stat_t;

/* MSK144, also on core 3 (mkrx.c) */
#define RX_MSK 6                        /* in place of a core number below: core 3's second channel */
#define MK_OUT 3
typedef struct {
    uint32_t seq, block;
    int32_t hz, snr;                    /* from 144.3615 MHz; dB in 2500 Hz */
    uint32_t how;                       /* bits put right + 256 * wrong bits in the sync words + 65536 * frames summed */
    uint32_t kinds, starts;             /* as in ft_msg_t */
    uint32_t text[FT_TEXT];
    uint32_t sum;
} mk_msg_t;
typedef struct { uint32_t blocks, lost, busy, messages, sum; } mk_stat_t;

/* WSPR, on core 5 beside the packet radio (wsprx.c) */
#define RX_WP  7                        /* in place of a core number: core 5's second channel */
#define WP_OUT 24                       /* as many as one period can have */
typedef struct {
    uint32_t seq, block;                /* block in which the 2 minutes began */
    int32_t hz10, drift10;              /* from 144.4905 MHz, 1/10 Hz; 1/10 Hz a minute */
    int32_t snr, ms;                    /* dB in 2500 Hz; late */
    uint32_t a[2];                      /* 50 bits, from the top */
    uint32_t sum;
} wp_msg_t;
typedef struct {
    uint32_t blocks, lost, busy, messages;
    uint32_t periods, late, tried;      /* looked through; lost as the one before took too long; signals tried in the last */
    uint32_t sum;
} wp_stat_t;

#ifdef _TMS320C6X
#define g_ft_out  ((ft_msg_t *)0x00800000u)             /* on core 0 */
#define g_cr_out  ((cr_msg_t *)0x00800900u)
#define g_tn_out  ((tn_msg_t *)0x00800E00u)
#define g_ft_stat (*(ft_stat_t *)0x00800F00u)
#define g_tn_stat (*(tn_stat_t *)0x00800F60u)
#define g_cr_stat (*(cr_stat_t *)0x00800F40u)
#define g_sb_stat (*(sb_stat_t *)0x00800F80u)
#define g_sb_out  ((sb_out_t *)0x00801000u)
#define g_qp_stat (*(qp_stat_t *)0x00800FC0u)
#define g_qp_out  ((qp_msg_t *)0x00802000u)
#define g_mk_stat (*(mk_stat_t *)0x00801F80u)
#define g_mk_out  ((mk_msg_t *)0x00804120u)
#define g_wp_out  ((wp_msg_t *)0x00804200u)
#define g_wp_stat (*(wp_stat_t *)0x00804580u)
#define g_ft_in   ((rx_block_t *)0x00801000u)           /* on core 2 */
#define g_cr_in   ((rx_block_t *)0x00801000u)           /* on core 3 */
#define g_tn_in   ((tn_block_t *)0x00800000u)           /* on core 3 */
#define g_mk_in   ((rx_block_t *)0x00806100u)
#define g_sb_in   ((rx_block_t *)0x00801000u)           /* on core 4 */
#define g_qp_in   ((rx_block_t *)0x00801000u)           /* on core 5 */
#define g_wp_in   ((rx_block_t *)0x00806100u)
#else
extern ft_msg_t g_ft_out[FT_OUT];
extern cr_msg_t g_cr_out[CR_OUT];
extern ft_stat_t g_ft_stat;
extern cr_stat_t g_cr_stat;
extern sb_out_t g_sb_out[SB_OUT];
extern sb_stat_t g_sb_stat;
extern qp_msg_t g_qp_out[QP_OUT];
extern qp_stat_t g_qp_stat;
extern mk_msg_t g_mk_out[MK_OUT];
extern mk_stat_t g_mk_stat;
extern tn_msg_t g_tn_out[TN_OUT];
extern tn_stat_t g_tn_stat;
extern tn_block_t g_tn_in[TN_IN];
extern rx_block_t g_ft_in[RX_IN], g_cr_in[RX_IN], g_sb_in[RX_IN], g_qp_in[RX_IN], g_mk_in[RX_IN], g_wp_in[RX_IN];
extern wp_msg_t g_wp_out[WP_OUT];
extern wp_stat_t g_wp_stat;
#endif

/* Core 0. core: 2 to 5, RX_MSK or RX_WP */
void rx_link_init(void);
void sb_clear(void);                    /* forget audio of an earlier run */
int sb_take(uint32_t block, uint32_t *w);               /* w: sb_out_t without the sum; 0: not there */
void rx_phase(uint32_t pos);            /* where in the 2 minutes of UTC block 0 began, or RX_NONE */
void rx_up(int up);                     /* core 4's channel is 5 kHz above its step */
void rx_send(int core, const int16_t *iq, uint32_t block);
void tn_send(void *audio);              /* a mon_audio_t */
uint32_t rx_inject(int core, uint32_t half, const uint8_t *iq);     /* 320 samples of a test signal; next wanted */
/* Core 2. poll: 0: nothing to do, 2: reported a message */
void ft_init(void);
int ft_poll(void);
/* Core 3 */
void cr_init(void);
int cr_poll(void);
void tn_init(void);
int tn_poll(void);
void mk_init(void);
int mk_poll(void);
/* Core 4 */
void sb_init(void);
int sb_poll(void);
/* Core 5. poll: as core 2 */
void qp_init(void);
int qp_poll(void);
void wx_init(void);
int wx_poll(void);
#endif
