#ifndef PLATFORM_H
#define PLATFORM_H
#include <stdint.h>

typedef struct {
    uint32_t device_id;
    uint32_t core;
    uint32_t pll_on;      /* 0 = bypass: CPU runs at the input clock */
    uint32_t pll_mult;    /* 1 in bypass */
    uint32_t l1p_cfg;
    uint32_t l1d_cfg;
} platform_info_t;

/* Returns 0 if this is not a C6472; nothing has been written in that case. */
int platform_init(platform_info_t *info);
uint32_t cycles_now(void);
/* Where another core has the variable at p; every core runs the same image.
   For writing only. */
void *core_addr(void *p, int core);
/* IQ image made by build.py iq: words magic, samples, rate, gain shift, then
   I/Q int16 pairs. NULL if there is none. */
const uint32_t *iq_image(void);
#endif
