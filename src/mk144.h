/* MSK144 receiver, see mk144.c. */
#ifndef MK144_H
#define MK144_H
#include <stdint.h>
typedef struct {
    uint8_t a77[10];                    /* the 77 bits, as in ft8_lib */
    int hard, sync, frames;             /* bits put right; wrong bits of 16 in the sync words; frames summed */
    float hz, snr;                      /* from 144.3615 MHz; dB in 2500 Hz */
    uint32_t at;                        /* 8 kS/s sample in the middle of it */
} mk_result_t;
void mk_setup(void);
void mk_reset(void);
void mk_put(const int16_t *iq);         /* 640 samples at 25 kS/s; the signal is 1000 Hz below 0 */
int mk_look(mk_result_t *o);
extern void (*mk_breathe)(void);
#endif
