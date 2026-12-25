#include "kernels.h"
#ifdef _TMS320C6X
#include <c6x.h>
#endif

/* Plain C: shows what the compiler achieves by itself. */
int32_t dot_c(const int16_t *RESTRICT a, const int16_t *RESTRICT b, int n)
{
    int i;
    int32_t sum = 0;
#ifdef _TMS320C6X
    _nassert(((int)a & 7) == 0);
    _nassert(((int)b & 7) == 0);
    #pragma MUST_ITERATE(8,,8)
#endif
    for (i = 0; i < n; i++) sum += (int32_t)a[i] * b[i];
    return sum;
}

/* Four 16-bit multiplies per iteration with DOTP2 on both multipliers.
   a and b must be 8-byte aligned and n a multiple of 4. */
int32_t dot_simd(const int16_t *RESTRICT a, const int16_t *RESTRICT b, int n)
{
#ifdef _TMS320C6X
    int i;
    int32_t s0 = 0, s1 = 0;
    #pragma MUST_ITERATE(4,,4)
    for (i = 0; i < n; i += 4) {
        double va = _amemd8_const(&a[i]);
        double vb = _amemd8_const(&b[i]);
        s0 += _dotp2(_lo(va), _lo(vb));
        s1 += _dotp2(_hi(va), _hi(vb));
    }
    return s0 + s1;
#else
    return dot_c(a, b, n);
#endif
}

void fir_q15(const int16_t *RESTRICT x, const int16_t *RESTRICT h,
             int16_t *RESTRICT y, int taps, int nout)
{
    int i, j;
    int32_t sum;
#ifdef _TMS320C6X
    #pragma MUST_ITERATE(4,,4)
#endif
    for (i = 0; i < nout; i++) {
        sum = 0;
#ifdef _TMS320C6X
        #pragma MUST_ITERATE(8,,8)
#endif
        for (j = 0; j < taps; j++) sum += (int32_t)x[i + j] * h[j];
        y[i] = (int16_t)(sum >> 12);
    }
}

void fft_q15(int16_t *RESTRICT x, const int16_t *RESTRICT tw, int n, int log2n)
{
    int i, j, k, bit, half, step, stage;

    for (i = 1, j = 0; i < n; i++) {            /* bit reversal */
        for (bit = n >> 1; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            int16_t t;
            t = x[2*i];   x[2*i]   = x[2*j];   x[2*j]   = t;
            t = x[2*i+1]; x[2*i+1] = x[2*j+1]; x[2*j+1] = t;
        }
    }
    half = 1;
    step = n >> 1;
    for (stage = 0; stage < log2n; stage++) {
        for (j = 0; j < half; j++) {
            int32_t wr = tw[2*j*step], wi = tw[2*j*step+1];
#ifdef _TMS320C6X
            /* Butterflies within one stage never touch the same element. */
            #pragma MUST_ITERATE(1)
#endif
            for (k = j; k < n; k += 2*half) {
                int m = k + half;
                int32_t br = x[2*m], bi = x[2*m+1];
                int32_t ar = x[2*k], ai = x[2*k+1];
                int32_t tr = (wr*br - wi*bi + 0x4000) >> 15;
                int32_t ti = (wr*bi + wi*br + 0x4000) >> 15;
                x[2*k]   = (int16_t)((ar + tr) >> 1);
                x[2*k+1] = (int16_t)((ai + ti) >> 1);
                x[2*m]   = (int16_t)((ar - tr) >> 1);
                x[2*m+1] = (int16_t)((ai - ti) >> 1);
            }
        }
        half <<= 1;
        step >>= 1;
    }
}

void mat_mul(const int16_t *RESTRICT a, const int16_t *RESTRICT b,
             int32_t *RESTRICT c, int n)
{
    int i, j, k;
    int32_t sum;
    for (i = 0; i < n; i++) {
        for (j = 0; j < n; j++) {
            sum = 0;
#ifdef _TMS320C6X
            #pragma MUST_ITERATE(8,,8)
#endif
            for (k = 0; k < n; k++) sum += (int32_t)a[i*n + k] * b[k*n + j];
            c[i*n + j] = sum;
        }
    }
}

void copy_words(const uint32_t *RESTRICT src, uint32_t *RESTRICT dst, int n)
{
    int i;
#ifdef _TMS320C6X
    _nassert(((int)src & 7) == 0);
    _nassert(((int)dst & 7) == 0);
    #pragma MUST_ITERATE(8,,8)
#endif
    for (i = 0; i < n; i++) dst[i] = src[i];
}

/* Bit-serial on purpose: branchy, scalar work rather than DSP work. */
uint32_t crc32_bits(const uint8_t *p, int n)
{
    uint32_t crc = 0xFFFFFFFFu;
    int i, b;
    for (i = 0; i < n; i++) {
        crc ^= p[i];
        for (b = 0; b < 8; b++)
            crc = (crc & 1u) ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
    }
    return ~crc;
}
