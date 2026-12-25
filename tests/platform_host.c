/* PC stand-in. Its "cycles" are fake; only the checksums mean anything. */
#include "platform.h"
static uint32_t t;
int platform_init(platform_info_t *i)
{
    i->device_id = 0x0009102Fu; i->core = 0; i->pll_on = 1; i->pll_mult = 25;
    i->l1p_cfg = i->l1d_cfg = 4;
    return 1;
}
void *core_addr(void *p, int core) { (void)core; return p; }
uint32_t cycles_now(void) { t += 1000000u; return t; }

/* PC: read the input image (the run starts in the project folder). */
#ifndef IMAGE
#define IMAGE "build/iq.bin"
#endif
#include <stdio.h>
#include <stdlib.h>
const uint32_t *iq_image(void)
{
    static uint32_t *img;
    FILE *f;
    long n;                     /* ftell returns long */
    if (img) return img;
    f = fopen(IMAGE, "rb");
    if (!f) return 0;
    fseek(f, 0, SEEK_END);
    n = ftell(f);
    fseek(f, 0, SEEK_SET);
    img = (uint32_t *)malloc((size_t)n + 4);
    if (img && fread(img, 1, (size_t)n, f) != (size_t)n) { free(img); img = 0; }
    fclose(f);
    return img;
}
