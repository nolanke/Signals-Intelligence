/* APRS / AX.25 receiver benchmark. Reads an IQ image (made by
   build.py iq) from iq_image(), decodes it, and prints every frame and the
   cycles each stage took. g_done: 1 = finished, 3 = not a C6472,
   4 = no valid IQ image. */
#include <stdio.h>
#include "aprs.h"
#include "aprs_tables.h"
#include "platform.h"

#define BLK 768                 /* complex input samples per block */
#define HIST (APRS_TAPS - 1)
#define NSTAGE 5

#ifdef _TMS320C6X
#pragma DATA_ALIGN(g_x, 8)
#endif
int16_t g_x[2 * (HIST + BLK)];
int16_t g_y[2 * (BLK / APRS_DECIM)];
int16_t g_audio[BLK / APRS_DECIM];
int32_t g_soft[BLK / APRS_DECIM];
aprs_frame_t g_frames[APRS_MAXFRAMES];
aprs_t g_rx;
platform_info_t g_info;
uint32_t g_cycles[NSTAGE];
volatile uint32_t g_done;

static const char *k_stage[NSTAGE] = {
    "read DDR2 into L2", "low-pass + decimate", "FM discriminator",
    "tone correlators", "clock, HDLC, CRC"
};

static uint32_t fnv(uint32_t h, uint32_t v) { return (h ^ v) * 16777619u; }

static void print_call(const uint8_t *a, int last_digi)
{
    int i, ssid = (a[6] >> 1) & 15;
    for (i = 0; i < 6 && (a[i] >> 1) != ' '; i++) putchar(a[i] >> 1);
    if (ssid) printf("-%d", ssid);
    if (last_digi && (a[6] & 0x80)) putchar('*');
}

/* Like Direwolf: SRC>DST,DIGI*:info, with control bytes as <0xNN>. */
static void print_frame(const aprs_frame_t *f)
{
    uint32_t i, n = 0, info;
    while (n < 10 && 7 * n + 6 < f->len && !(f->data[7 * n + 6] & 1)) n++;
    print_call(f->data + 7, 0);
    putchar('>');
    print_call(f->data, 0);
    for (i = 2; i <= n; i++) {
        int last = 1;
        if (i < n && (f->data[7 * i + 6] & 0x80) && (f->data[7 * (i + 1) + 6] & 0x80)) last = 0;
        putchar(',');
        print_call(f->data + 7 * i, last);
    }
    putchar(':');
    info = 7 * (n + 1);
    if (info < f->len) {
        uint8_t c = f->data[info];
        info += ((c & 1) == 0 || (c & 0xEF) == 0x03) ? 2 : f->len;   /* I or UI: PID */
    }
    for (i = info; i < f->len; i++) {
        uint8_t c = f->data[i];
        if (c >= 32 && c < 127) putchar(c); else printf("<0x%02x>", c);
    }
    printf("\nHEX ");
    for (i = 0; i < f->len; i++) printf("%02x", f->data[i]);
    putchar('\n');
}

int main(void)
{
    const uint32_t *img;
    const uint32_t *src;
    uint32_t total, done = 0, t, h_audio = 2166136261u, h_soft = 2166136261u;
    int gain, i, n, k;

    if (!platform_init(&g_info)) {
        g_done = 3;
        printf("Not a C6472: device ID %08x. Stopped.\n", (unsigned)g_info.device_id);
        return 3;
    }
    img = iq_image();
    if (!img || img[0] != APRS_MAGIC || img[2] != APRS_RATE || img[3] > 15) {
        g_done = 4;
        printf("No IQ image (magic %08x, rate %u). Load build/iq.bin first.\n",
               img ? (unsigned)img[0] : 0u, img ? (unsigned)img[2] : 0u);
        return 4;
    }
    total = img[1];
    gain = (int)img[3];
    src = img + 4;
    aprs_init(&g_rx, g_frames);
    for (i = 0; i < 2 * HIST; i++) g_x[i] = 0;

    while (total - done >= APRS_DECIM) {
        uint32_t *dst = (uint32_t *)(void *)(g_x + 2 * HIST);
        n = (int)(total - done < BLK ? total - done : BLK);
        n -= n % APRS_DECIM;

        t = cycles_now();                                    /* one I/Q pair = one word */
        for (k = 0; k < n; k++) dst[k] = src[done + (uint32_t)k];
        g_cycles[0] += cycles_now() - t;

        t = cycles_now();
        aprs_fir_decim(g_x, g_y, n, gain);
        g_cycles[1] += cycles_now() - t;

        t = cycles_now();
        aprs_fm_disc(&g_rx, g_y, g_audio, n / APRS_DECIM);
        g_cycles[2] += cycles_now() - t;

        t = cycles_now();
        aprs_afsk(&g_rx, g_audio, g_soft, n / APRS_DECIM);
        g_cycles[3] += cycles_now() - t;

        t = cycles_now();
        aprs_bits(&g_rx, g_soft, n / APRS_DECIM);
        g_cycles[4] += cycles_now() - t;

        for (k = 0; k < n / APRS_DECIM; k++) {
            h_audio = fnv(h_audio, (uint16_t)g_audio[k]);
            h_soft = fnv(h_soft, (uint32_t)g_soft[k]);
        }
        for (k = 0; k < 2 * HIST; k++) g_x[k] = g_x[2 * n + k];
        done += (uint32_t)n;
    }

    printf("APRS receiver, core %u, PLL x%u, %u samples at %u Hz, gain shift %d\n",
           (unsigned)g_info.core, (unsigned)g_info.pll_mult, (unsigned)done,
           (unsigned)APRS_RATE, gain);
    for (i = 0; i < (int)g_rx.nframes && i < APRS_MAXFRAMES; i++) {
        /* audio rate = APRS_RATE / 3; at < 2^20 here, so no overflow */
        uint32_t ms = g_frames[i].at * 3000u / APRS_RATE;
        printf("FRAME %d at %u.%03u s: ", i + 1, (unsigned)(ms / 1000u), (unsigned)(ms % 1000u));
        print_frame(&g_frames[i]);
    }
    printf("%u frames, %u bad CRC\n", (unsigned)g_rx.nframes, (unsigned)g_rx.crc_errors);
    printf("CHECK audio %08x soft %08x\n", (unsigned)h_audio, (unsigned)h_soft);
    {
        uint32_t sum = 0;
        printf("%-22s %11s %13s\n", "stage", "cycles", "cycles/sample");
        for (i = 0; i < NSTAGE; i++) {
            printf("%-22s %11u %9u.%u\n", k_stage[i], (unsigned)g_cycles[i],
                   (unsigned)(g_cycles[i] / done), (unsigned)(g_cycles[i] % done * 10u / done));
            sum += g_cycles[i];
        }
        printf("%-22s %11u %9u.%u  per input sample at %u Hz\n", "total", (unsigned)sum,
               (unsigned)(sum / done), (unsigned)(sum % done * 10u / done), (unsigned)APRS_RATE);
    }
    printf("DONE\n");
    g_done = 1;
    return 0;
}
