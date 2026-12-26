/* Many narrow FM channels at once from one RTL-SDR stream: 8-bit I/Q at
   2.4 MS/s, split into 192 channels of 12.5 kHz (polyphase filter and FFT),
   each at 25 kS/s. Squelch, FM discriminator and 12.5 kS/s audio for the
   chosen ones; one of them can be upper sideband instead. Portable C89, no hardware access. */
#ifndef MONITOR_H
#define MONITOR_H
#include <stdint.h>
#include "kernels.h"
#include "monitor_tables.h"
#define MON_MAX   672           /* complex samples per call, at most */
#define MON_CH    51            /* channels at most */
#define MON_VOICE 44            /* of these with FM audio, or MON_BEACON */
#define MON_BLK   640           /* channel samples per block: 25.6 ms */
#define MON_AUDIO (MON_BLK / 2)
#define MON_RING  150           /* audio blocks kept for the PC to fetch */

typedef struct {
    uint32_t ch;                /* channel index + 256 if a signal was there (FM)
                                   + 65536 * shift, + 2^23 if the tuning is sure,
                                   + 2^24 * tuning (USB), see rxlink.h */
    uint32_t block;             /* block number since the start */
    uint32_t power;             /* FM: mean of I*I + Q*Q; full scale is 2^28.
                                   USB: 16 * mean square of the lower sideband */
    int16_t pcm[MON_AUDIO];     /* FM: 65536 = twice the channel sample rate.
                                   USB: pcm * 2^shift / 2^14, units of I and Q */
} mon_audio_t;

typedef struct { uint32_t power; uint16_t ratio; uint8_t open; int8_t bin, mode; } mon_level_t;

/* Every one of the 192 steps, for the list of active frequencies. */
typedef struct {
    uint32_t power;             /* mean power in the last block, as in mon_level_t */
    uint32_t heard;             /* the same in the last block with a steady signal */
    uint16_t count;             /* blocks with a steady signal so far; wraps */
} mon_band_t;
/* A lost byte in the dongle's stream swaps I and Q, half a sample apart. Each
   signal then appears at its own step and, mirrored, on the other side of the
   centre. Blocks that looked like that (low half) and steady signals without
   such a twin (high half), so far; each half wraps. */
extern uint32_t g_mon_slip;
extern mon_band_t g_mon_band[MON_M];                /* index: step, + 192 if negative */

void mon_init(void);
enum { MON_FM = 0, MON_USB = 1, MON_PACKET = 2, MON_FT8 = 3, MON_CW = 4, MON_QPSK = 5, MON_PICTURE = 6, MON_BETWEEN = 7, MON_BEACON = 8, MON_USB_UP = 9, MON_MSK = 10, MON_INPUT = 11 };
/* list: n pairs of channel number (-96..95, steps of 12.5 kHz from the centre)
   and mode. MON_USB at most once: it has no squelch, all its audio is sent,
   6.2 s late, by way of core 4, which tunes it.
   MON_USB_UP: the same, but of a channel 5 kHz above the step. One of the two at most.
   MON_PACKET, MON_FT8, MON_CW, MON_QPSK, MON_MSK: go to another core, see packet.h and rxlink.h; no audio.
   MON_INPUT, WK_CH times at most: as MON_FM, of which it becomes one, and weak.c looks for weak carriers too.
   MON_PICTURE: FM whose squelch, once open, stays open until 30 s without a signal, as a
   fade must not cut a picture.
   MON_BETWEEN, at most once: the same for a satellite between this step and the next one up,
   which Doppler moves from one to the other: both are added up to one channel.
   MON_BEACON, at most once: 5.5 kHz below this step, 781.25 complex samples a second, 800 Hz wide
   and 8 times as strong as I and Q; no squelch. 160 of them, I first, every 8 blocks in place of audio;
   block: the last of the 8. For tools/beacon.py. The step itself also goes to core 5, for WSPR (wsprx.c).
   MON_PACKET PK_CH times at most, numbered in the order of the list. */
int mon_channels(const int8_t *list, int n);
void mon_run(const uint8_t *RESTRICT u, int n);     /* n: a multiple of 96 */
extern mon_level_t g_mon_level[MON_CH];
extern mon_audio_t g_mon_ring[MON_RING];
extern uint32_t g_mon_count, g_mon_hash;            /* audio blocks written, their hash */
extern uint32_t g_mon_late;                         /* USB blocks core 4 did not make in time */
void mon_ssb(uint32_t now);                         /* also for a test signal: the block just sent */
extern int g_mon_nch;
#endif
