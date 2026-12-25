/* The second look at an FT8 candidate, with the phase of its tones. See ft8fine.c. */
#ifndef FT8FINE_H
#define FT8FINE_H
#include <stdint.h>

#define FF_LEN 46500                    /* complex samples at 3125 S/s: 14.88 s */

/* x: FF_LEN samples I, Q. start: sample at which the message begins, about, may be negative.
   bin: its lowest tone in steps of 3.125 Hz from 0. 91 bits, packed: message and CRC. Returns the
   number of tries it took, or 0. */
/* Takes the message just decoded, as 79 tones, out of x. Returns its mean power, x 1024. */
float ff_remove(int16_t *x, const uint8_t *tones);
int ff_decode(const int16_t *x, int start, int bin, uint8_t *a91);
#endif
