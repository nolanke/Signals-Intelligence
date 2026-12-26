/* UDP service: receives I/Q samples, runs the APRS receiver, returns frames.
   Every datagram starts with four little-endian words:
     request: magic, type, a, b          answer: magic, type + 0x80, ...
   type 0 HELLO                          -> STATUS
        1 START  a = session, b = mode (0: 16-bit I/Q at 39062 S/s, 1: RTL-SDR
                 bytes at 1.25 MS/s, 2: RTL-SDR bytes at 2.4 MS/s for
                 monitor.c) + 256 * gain shift (mode 0)            -> STATUS
        2 DATA   a = sequence from 0, b = session, then samples. STATUS comes
                 back for every 8th, and for any that is out of order
        3 FLUSH  a = 0, b = session: decode what is left       -> STATUS
        4 FRAME  a = index  -> magic, 0x84, index, length, time, bytes
     Mode 2 only, b = session:
        5 CHANS  a = count, then two signed bytes per channel:
                 number, mode (monitor.h)                          -> STATUS
        6 AUDIO  a = index  -> magic, 0x86, index, 0, mon_audio_t
        7 LEVELS            -> magic, 0x87, count, g_mon_slip, mon_level_t each
        8 BAND   a = 0 or 1 -> magic, 0x88, a, 0, then mon_band_t of steps 0-95
                               or 96-191, 10 bytes each
        9 PACKET a = index  -> magic, 0x89, index, packets so far, blocks decoded by
                               core 1, blocks lost, bad CRCs, busy kilocycles; then,
                               if there is such a packet, block, length, receiver, bytes
       10 SLOT   a = where in a 15 s FT8 period sample 0 was, 0-374999 at
                 25 kS/s                                           -> STATUS
       11 INJECT a = count from 0, 320 I/Q pairs of 16 bits at 25 kS/s in place of
                 the FT8 channel, or with a + 2^31 the CW channel, a + 2^30 the SSB channel,
                 both the 3600 bit/s packet channel, a + 2^29 the MSK144 channel, for tests
                                   -> magic, 0x8B, next a wanted
       12 FT8    a = index  -> magic, 0x8C, index, 0, ft_stat_t without its sum; then,
                               if there is such a message, ft_msg_t from block to text
       13 CW     the same with 0x8D, cr_stat_t and cr_msg_t
       15 QPSK   the same with 0x8F, qp_stat_t and qp_msg_t
       17 MSK    the same with 0x91, mk_stat_t and mk_msg_t
       18 WSPR   the same with 0x92, wp_stat_t and wp_msg_t
       19 KEYUP  a = index  -> magic, 0x93, index, 0, parts so far; then, if there is such a part, ku_part_t (keyup.h)
       20 WEAK   the same with 0x94 and wk_spec_t (weak.h)
       16 TONE   the same with 0x90, tn_stat_t and tn_msg_t
       14 SSB    a = 0  -> magic, 0x8E, 0, blocks core 4 made too late, sb_stat_t
                 without its sum. The audio comes with 6
   STATUS words: magic, type, next sequence, frames (mode 2: audio blocks),
     session, I/Q samples,
     bad CRCs, hash of down-converter output, of audio, of soft bits,
     busy kilocycles, frames at the driver: good, bad, queue restarts */
#ifndef NETAPP_H
#define NETAPP_H
#include <stdint.h>
#define APP_MAGIC 0x31505344u   /* "DSP1" */
#define APP_PORT  6472u
#define APP_STATUS_WORDS 14
extern uint32_t g_app_ext[4];   /* last four STATUS words, set by the main loop */
void app_init(void);
uint32_t app_udp(const uint8_t *data, uint32_t len, uint8_t *out);
#endif
