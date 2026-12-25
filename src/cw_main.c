/* CW decoder benchmark. Reads a CW image (made by build.py cw-image) from
   iq_image(): words magic, cases, rate, 0; then per case words samples,
   tone Hz, 0, 0 and the int16 samples, padded to a word. Prints the text of
   each case and the cycles per stage. g_done: 1 = finished, 3 = not a C6472,
   4 = no valid image. */
#include <stdio.h>
#include "cw.h"
#include "cw_tables.h"
#include "platform.h"

#define BLKS 20                          /* CW blocks per read from DDR2 */
#define NSTAGE 4
#define SEARCH_FRAMES 46                 /* about 4 s at 12 kHz */
#define MAXTEXT 256

#ifdef _TMS320C6X
#pragma DATA_ALIGN(g_x, 8)
#endif
int16_t g_x[BLKS * CW_N];
int32_t g_lvl[BLKS];
char g_text[MAXTEXT];
int16_t g_fx[CW_FFT];
int16_t g_fwork[2 * CW_FFT];
int32_t g_spec[CW_FFT / 2];
cw_t g_cw;
platform_info_t g_info;
uint32_t g_cycles[NSTAGE];
volatile uint32_t g_done;

static const char *k_stage[NSTAGE] = { "read DDR2 into L2", "tone search (FFT)",
                                        "tone detector", "decoder" };

int main(void)
{
    const uint32_t *img, *p;
    uint32_t ncase, c, total = 0, t;
    int i;

    if (!platform_init(&g_info)) {
        g_done = 3;
        printf("Not a C6472: device ID %08x. Stopped.\n", (unsigned)g_info.device_id);
        return 3;
    }
    img = iq_image();
    if (!img || img[0] != CW_MAGIC || img[2] != CW_RATE || img[1] == 0 || img[1] > 16) {
        g_done = 4;
        printf("No CW image (magic %08x). Load build/cw.bin first.\n", img ? (unsigned)img[0] : 0u);
        return 4;
    }
    ncase = img[1];
    p = img + 4;
    printf("CW decoder, core %u, PLL x%u, %u cases at %u Hz\n", (unsigned)g_info.core,
           (unsigned)g_info.pll_mult, (unsigned)ncase, (unsigned)CW_RATE);
    for (c = 0; c < ncase; c++) {
        uint32_t n = p[0], tone = p[1], done = 0;
        const uint32_t *src = p + 4;
        uint32_t f16, fr, k;
        /* find the tone in the first frames; reading DDR2 counts as read */
        for (k = 0; k < CW_FFT / 2; k++) g_spec[k] = 0;
        for (fr = 0; fr < SEARCH_FRAMES && (fr + 1) * CW_FFT <= n; fr++) {
            uint32_t *dst = (uint32_t *)(void *)g_fx;
            t = cycles_now();
            for (k = 0; k < CW_FFT / 2; k++) dst[k] = src[fr * CW_FFT / 2 + k];
            g_cycles[0] += cycles_now() - t;
            t = cycles_now();
            cw_spectrum_add(g_fx, g_fwork, g_spec);
            g_cycles[1] += cycles_now() - t;
        }
        f16 = fr ? cw_peak(g_spec, CW_RATE, 300u, 1200u) : tone * 16u;
        cw_init(&g_cw, (f16 >> 4) * CW_STEP_PER_HZ + (f16 & 15u) * (CW_STEP_PER_HZ / 16u),
                g_text, MAXTEXT);
        while (n - done >= CW_N) {
            uint32_t *dst = (uint32_t *)(void *)g_x, k, words;
            int nb = (int)((n - done) / CW_N);
            if (nb > BLKS) nb = BLKS;
            words = (uint32_t)nb * CW_N / 2;

            t = cycles_now();                    /* two samples per word */
            for (k = 0; k < words; k++) dst[k] = src[done / 2 + k];
            g_cycles[0] += cycles_now() - t;

            t = cycles_now();
            cw_tone(&g_cw, g_x, g_lvl, nb);
            g_cycles[2] += cycles_now() - t;

            t = cycles_now();
            cw_decode(&g_cw, g_lvl, nb);
            g_cycles[3] += cycles_now() - t;
            done += (uint32_t)nb * CW_N;
        }
        t = cycles_now();
        cw_finish(&g_cw);
        g_cycles[3] += cycles_now() - t;
        printf("CW %u: %s\n", (unsigned)(c + 1), g_text);
        printf("   %u.%u s, tone found at %u.%u Hz, dot %u ms\n", (unsigned)(n / CW_RATE),
               (unsigned)(n % CW_RATE * 10u / CW_RATE), (unsigned)(f16 >> 4),
               (unsigned)((f16 & 15u) * 10u / 16u),
               (unsigned)((g_cw.lg - g_cw.sh) / 2 * CW_N * 1000 / 16 / CW_RATE));
        total += done;
        p = src + (n + 1) / 2;
    }
    {
        uint32_t sum = 0;
        printf("%-22s %11s %13s\n", "stage", "cycles", "cycles/sample");
        for (i = 0; i < NSTAGE; i++) {
            printf("%-22s %11u %9u.%u\n", k_stage[i], (unsigned)g_cycles[i],
                   (unsigned)(g_cycles[i] / total), (unsigned)(g_cycles[i] % total * 10u / total));
            sum += g_cycles[i];
        }
        printf("%-22s %11u %9u.%u  per sample at %u Hz\n", "total", (unsigned)sum,
               (unsigned)(sum / total), (unsigned)(sum % total * 10u / total), (unsigned)CW_RATE);
    }
    printf("DONE\n");
    g_done = 1;
    return 0;
}
