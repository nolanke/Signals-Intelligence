/* See share.h. */
#include "share.h"
#include "platform.h"

static uint32_t sum_of(const volatile uint32_t *w, int n)
{
    uint32_t s = 0x5A17u;
    int i;
    for (i = 0; i < n; i++) s = (s << 1 | s >> 31) + w[i];
    return s;
}

int share_ok(const void *p, int words)
{
    const volatile uint32_t *w = (const volatile uint32_t *)p;
    return sum_of(w, words) == w[words];
}

/* Copy a record to the address `to` in another core's memory, sum last. */
void share_push(void *to, const void *from, int words, int core)
{
    volatile uint32_t *d = (volatile uint32_t *)core_addr(to, core);
    const uint32_t *s = (const uint32_t *)from;
    int i;
    d[words] = ~sum_of(s, words);               /* not valid while it is written */
    for (i = 0; i < words; i++) d[i] = s[i];
    d[words] = sum_of(s, words);
}
