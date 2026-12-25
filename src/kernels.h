/* Portable benchmark kernels. No hardware access here. C89. */
#ifndef KERNELS_H
#define KERNELS_H
#include <stdint.h>

#ifdef _TMS320C6X
#define RESTRICT restrict
#else
#define RESTRICT
#endif

#define DOT_N     1024
#define FIR_TAPS  64
#define FIR_OUT   256
#define FFT_N     1024
#define FFT_LOG2  10
#define MAT_N     32
#define COPY_WORDS 8192
#define CRC_BYTES 1024

int32_t dot_c(const int16_t *RESTRICT a, const int16_t *RESTRICT b, int n);
int32_t dot_simd(const int16_t *RESTRICT a, const int16_t *RESTRICT b, int n);
void fir_q15(const int16_t *RESTRICT x, const int16_t *RESTRICT h,
             int16_t *RESTRICT y, int taps, int nout);
/* In place, interleaved re/im, scaled by 1/2 per stage (1/N overall). */
void fft_q15(int16_t *RESTRICT x, const int16_t *RESTRICT tw, int n, int log2n);
void mat_mul(const int16_t *RESTRICT a, const int16_t *RESTRICT b,
             int32_t *RESTRICT c, int n);
void copy_words(const uint32_t *RESTRICT src, uint32_t *RESTRICT dst, int n);
uint32_t crc32_bits(const uint8_t *p, int n);
#endif
