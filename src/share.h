/* Records passed from one core to another. The cores only write into each
   other's memory, never read it: see core_addr() in platform.h. Every record is
   32-bit words with a check sum last, so half-written ones are not used. */
#ifndef SHARE_H
#define SHARE_H
#include <stdint.h>
#define SHARE_WORDS(t) ((int)(sizeof(t) / 4) - 1)       /* without the sum */
void share_push(void *to, const void *from, int words, int core);
int share_ok(const void *p, int words);
#endif
