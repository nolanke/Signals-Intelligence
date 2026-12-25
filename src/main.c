/* TMS320C6472 single-core benchmark. Results are in g_bench and, when a
   debugger is attached, on the CCS console. */
#include <stdio.h>
#include "kernels.h"
#include "platform.h"
#include "tables.h"

/* CLKIN1FREQ in TI's evmc6472.gel. It only affects the MHz, time and rate
   columns. Cycle counts do not use it. */
#ifndef CLKIN_MHZ
#define CLKIN_MHZ 25u
#endif
#define RUNS 10

typedef struct {
    const char *name;
    const char *unit;
    uint32_t work;        /* units of work per run */
    void (*prepare)(void);
    uint32_t (*run)(void);
    uint32_t (*check)(uint32_t ret);
    uint32_t expected;
    uint32_t first, best, checksum, pass;
} bench_t;

#ifdef _TMS320C6X
#pragma DATA_ALIGN(g_a, 8)
#pragma DATA_ALIGN(g_b, 8)
#pragma DATA_ALIGN(g_fft, 8)
#pragma DATA_ALIGN(g_src, 8)
#pragma DATA_ALIGN(g_dst, 8)
#endif
int16_t  g_a[DOT_N];
int16_t  g_b[DOT_N];
int16_t  g_y[FIR_OUT];
int16_t  g_fft[2 * FFT_N];
int32_t  g_c[MAT_N * MAT_N];
uint32_t g_src[COPY_WORDS];
uint32_t g_dst[COPY_WORDS];
platform_info_t g_info;
volatile uint32_t g_done;     /* 1 = all passed, 2 = failure, 3 = wrong chip */

static uint32_t rng;
static int16_t next_sample(void)      /* -1024 .. 1023, so sums fit 32 bits */
{
    rng = rng * 1664525u + 1013904223u;
    return (int16_t)((int32_t)((rng >> 16) & 0x7FFu) - 1024);
}

static uint32_t mix(uint32_t h, uint32_t v) { return (h ^ v) * 16777619u; }
#define SEED 2166136261u

static void prep_ab(void)
{
    int i;
    rng = 1u;
    for (i = 0; i < DOT_N; i++) { g_a[i] = next_sample(); g_b[i] = next_sample(); }
}
static void prep_fft(void)
{
    int i;
    rng = 1u;
    for (i = 0; i < 2 * FFT_N; i++) g_fft[i] = (int16_t)(next_sample() * 16);
}
static void prep_copy(void)
{
    int i;
    for (i = 0; i < COPY_WORDS; i++) { g_src[i] = (uint32_t)i * 2654435761u; g_dst[i] = 0; }
}

static uint32_t run_dot_c(void)    { return (uint32_t)dot_c(g_a, g_b, DOT_N); }
static uint32_t run_dot_simd(void) { return (uint32_t)dot_simd(g_a, g_b, DOT_N); }
static uint32_t run_fir(void)  { fir_q15(g_a, g_b, g_y, FIR_TAPS, FIR_OUT); return 0; }
static uint32_t run_fft(void)  { fft_q15(g_fft, k_twiddle, FFT_N, FFT_LOG2); return 0; }
static uint32_t run_mat(void)  { mat_mul(g_a, g_b, g_c, MAT_N); return 0; }
static uint32_t run_copy(void) { copy_words(g_src, g_dst, COPY_WORDS); return 0; }
static uint32_t run_crc(void)  { return crc32_bits(k_crc_input, CRC_BYTES); }

static uint32_t chk_ret(uint32_t r) { return r; }
static uint32_t chk_fir(uint32_t r)
{ int i; r = SEED; for (i = 0; i < FIR_OUT; i++) r = mix(r, (uint32_t)(int32_t)g_y[i]); return r; }
static uint32_t chk_fft(uint32_t r)
{ int i; r = SEED; for (i = 0; i < 2*FFT_N; i++) r = mix(r, (uint32_t)(int32_t)g_fft[i]); return r; }
static uint32_t chk_mat(uint32_t r)
{ int i; r = SEED; for (i = 0; i < MAT_N*MAT_N; i++) r = mix(r, (uint32_t)g_c[i]); return r; }
static uint32_t chk_copy(uint32_t r)
{ int i; r = SEED; for (i = 0; i < COPY_WORDS; i++) r = mix(r, g_dst[i]); return r; }

bench_t g_bench[] = {
 {"dot product, plain C", "MAC",   DOT_N,            prep_ab,  run_dot_c,    chk_ret, EXP_DOT, 0,0,0,0},
 {"dot product, SIMD",    "MAC",   DOT_N,            prep_ab,  run_dot_simd, chk_ret, EXP_DOT, 0,0,0,0},
 {"FIR 64 taps x 256",    "MAC",   FIR_TAPS*FIR_OUT, prep_ab,  run_fir,      chk_fir, EXP_FIR, 0,0,0,0},
 {"FFT 1024 complex",     "bfly",  FFT_N/2*FFT_LOG2, prep_fft, run_fft,      chk_fft, EXP_FFT, 0,0,0,0},
 {"matrix 32x32",         "MAC",   MAT_N*MAT_N*MAT_N,prep_ab,  run_mat,      chk_mat, EXP_MAT, 0,0,0,0},
 {"copy 32 KB in L2",     "byte",  COPY_WORDS*4,     prep_copy,run_copy,     chk_copy,EXP_COPY,0,0,0,0},
 {"CRC-32 bitwise 1 KB",  "byte",  CRC_BYTES,        prep_ab,  run_crc,      chk_ret, EXP_CRC, 0,0,0,0}
};
#define NBENCH ((int)(sizeof g_bench / sizeof g_bench[0]))

static void measure(bench_t *b, uint32_t overhead)
{
    int i;
    uint32_t t0, t, r;
    b->best = 0xFFFFFFFFu;
    b->pass = 1;
    for (i = 0; i < RUNS; i++) {
        b->prepare();
        t0 = cycles_now();
        r = b->run();
        t = cycles_now() - t0 - overhead;
        if (i == 0) b->first = t;
        if (t < b->best) b->best = t;
        b->checksum = b->check(r);
        if (b->checksum != b->expected) b->pass = 0;
    }
}

static void clock_check(void)
{
    /* About 20-28 s with the PLL on, 20 s in bypass with a 25 MHz input. */
    uint32_t chunks = g_info.pll_on ? 140u : 5u, i, t0;
    printf("\nClock check: time from START to STOP with a stopwatch.\nSTART\n");
    fflush(stdout);
    for (i = 0; i < chunks; i++) {
        t0 = cycles_now();
        while (cycles_now() - t0 < 100000000u) { }
    }
    printf("STOP\nCPU MHz = %u / seconds\n", (unsigned)(chunks * 100u));
}

int main(void)
{
    int i, ok = 1;
    uint32_t t0, overhead, mhz, us10, rate10;

    if (!platform_init(&g_info)) {
        g_done = 3;
        printf("Not a C6472: device ID %08x. Stopped.\n", (unsigned)g_info.device_id);
        return 3;
    }
    t0 = cycles_now();
    overhead = cycles_now() - t0;
    for (i = 0; i < NBENCH; i++) {
        measure(&g_bench[i], overhead);
        if (!g_bench[i].pass) ok = 0;
    }
    g_done = ok ? 1u : 2u;

    mhz = CLKIN_MHZ * g_info.pll_mult;
    printf("C6472 core %u, device ID %08x, L1P/L1D mode %u/%u\n",
           (unsigned)g_info.core, (unsigned)g_info.device_id,
           (unsigned)(g_info.l1p_cfg & 7u), (unsigned)(g_info.l1d_cfg & 7u));
    printf("PLL %s, x%u: %u MHz IF the input clock is %u MHz\n",
           g_info.pll_on ? "on" : "BYPASSED (slow! run the GEL file first)",
           (unsigned)g_info.pll_mult, (unsigned)mhz, (unsigned)CLKIN_MHZ);
    printf("%-22s %9s %9s %9s %12s  %s\n", "test", "first cyc", "best cyc",
           "best us", "rate", "result");
    for (i = 0; i < NBENCH; i++) {
        bench_t *b = &g_bench[i];
        uint32_t c = b->best ? b->best : 1u;
        us10 = c * 10u / mhz;
        rate10 = mhz * b->work * 10u / c;
        printf("%-22s %9u %9u %7u.%u %6u.%u M%s/s  %s\n", b->name,
               (unsigned)b->first, (unsigned)b->best,
               (unsigned)(us10 / 10u), (unsigned)(us10 % 10u),
               (unsigned)(rate10 / 10u), (unsigned)(rate10 % 10u), b->unit,
               b->pass ? "PASS" : "FAIL");
        if (!b->pass) printf("   checksum %08x, expected %08x\n",
                             (unsigned)b->checksum, (unsigned)b->expected);
    }
    printf("%s\n", ok ? "ALL PASS" : "FAILURES - ignore the timings");
    clock_check();
    return ok ? 0 : 2;
}
