/* WSPR receiver: finds and decodes the signals of one 2-minute period within 100 Hz of
   144.4905 MHz. The method, sync word and metric table are those of WSJT-X (wsprd.c, GPL v3,
   Copyright (C) 2001-2018 by Joe Taylor, K1JT, and Steven Franke, K9AN), the sequential decoder is
   after fano.c, Copyright 1994 Phil Karn, KA9Q; written anew for integers. C89, no hardware access. */
#ifndef WSPR_H
#define WSPR_H
#include <stdint.h>
#define WP_SLOT 3000000u                /* samples at 25 kS/s in 2 minutes */
#define WP_IN   640                     /* samples at once */
#define WP_N    42752                   /* kept of a period: 114 s at 375 S/s */
#define WP_MAX  24                      /* messages in a period, at most */

typedef struct {
    uint8_t a[7];                       /* 50 bits, the first on top: callsign 28, locator and power 22 */
    float hz, drift, snr, sync;         /* from 144.4905 MHz; Hz a minute; dB in 2500 Hz */
    int32_t ms;                         /* late: 0 if it began 1 s into the period */
} wp_result_t;

void wp_setup(void);
/* iq: WP_IN samples of the step at 144.4875 MHz, pos: place of the first in the 2 minutes.
   Returns 1 if a period is complete: call wp_look(); -1: it is lost, as wp_look() still has the one before. */
int wp_put(const int16_t *iq, uint32_t pos);
void wp_reset(void);                    /* forget the period under way */
/* Decodes the last complete period. Returns the number of messages. */
int wp_look(wp_result_t *out);
extern void (*wp_breathe)(void);        /* called often during wp_look(), for other work */
extern int32_t g_wp_tried;              /* signals tried in the last period */
#endif
