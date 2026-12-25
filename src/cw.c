/* See cw.h. Morse and sine tables are in cw_tables.h, made by build.py. */
#include "cw.h"
#include "cw_tables.h"
#include "tables.h"                     /* k_twiddle, for the Hann window */

void cw_init(cw_t *s, uint32_t tone_step, char *out, uint32_t maxout)
{
    unsigned char *p = (unsigned char *)s;
    unsigned i;
    for (i = 0; i < sizeof *s; i++) p[i] = 0;
    s->step = tone_step;
    s->code = 1;
    s->out = out;
    s->maxout = maxout;
}

void cw_tone(cw_t *s, const int16_t *RESTRICT x, int32_t *RESTRICT lvl, int nblk)
{
    int b, k;
    uint32_t ph = s->ph, step = s->step;
    for (b = 0; b < nblk; b++) {
        int32_t i = 0, q = 0, ai, aq;
        for (k = 0; k < CW_N; k++) {
            int32_t v = x[b * CW_N + k];
            i += (v * k_cw_sin[((ph >> 24) + 64) & 255]) >> 10;
            q += (v * k_cw_sin[ph >> 24]) >> 10;
            ph += step;
        }
        s->ci[s->cidx] = i;
        s->cq[s->cidx] = q;
        if (++s->cidx == 3) s->cidx = 0;
        i = s->ci[0] + s->ci[1] + s->ci[2];
        q = s->cq[0] + s->cq[1] + s->cq[2];
        ai = i < 0 ? -i : i;
        aq = q < 0 ? -q : q;
        lvl[b] = ai > aq ? ai + (aq >> 2) + (aq >> 3) : aq + (ai >> 2) + (ai >> 3);
    }
    s->ph = ph;
}

#define CW_WARMUP 8               /* blocks; the input must start with no tone */

static void put(cw_t *s, char c)
{
    if (s->nout + 1 < s->maxout) s->out[s->nout++] = c;
}

static void letter(cw_t *s)
{
    if (s->code > 1) put(s, s->code < 256 ? k_morse[s->code] : '*');
    s->code = 1;
}

/* One key-down of `mark` blocks after a key-up of `gap` blocks. The detector
   lengthens marks and shortens gaps by the same c, so with dot d:
   dot = d + c, dash = 3d + c, so d = (dash - dot) / 2. */
static void element(cw_t *s, int32_t gap, int32_t mark)
{
    int32_t d = (s->lg - s->sh) / 2, c = s->sh - d, g = gap * 16, m = mark * 16;
    if (g > 5 * d - c) {
        letter(s);
        if (s->nout && s->out[s->nout - 1] != ' ') put(s, ' ');
    } else if (g > 2 * d - c) {
        letter(s);
    }
    if (s->code < 256) s->code <<= 1;
    if (2 * m < s->sh + s->lg) {
        s->sh += (m - s->sh) / 8;
    } else {
        s->code |= 1;
        s->lg += (m - s->lg) / 8;
    }
}

static int weak(const cw_t *s, int32_t peak)   /* peak in the bottom third: noise */
{
    return peak < s->lo + (s->hi - s->lo) / 3;
}

static int32_t glitch(const cw_t *s)    /* marks or gaps under half a dot are noise */
{
    int32_t g = s->locked ? (s->lg - s->sh) / 2 / 16 / 2 : 2;
    return g < 2 ? 2 : g;
}

/* Learning: marks are only collected until CW_LOCK strong ones have been
   seen. Those are split into two groups (dots, dashes) by repeated
   averaging. Returns 1 when the lengths are known. */
#define CW_LOCK 8
static int learn(cw_t *s, int32_t mark, int32_t peak, int force)
{
    int i, it, n = 0;
    int32_t mn = 0x7FFFFFFF, mx = 0;
    if (mark && s->nq < CW_QUEUE) { s->qm[s->nq] = mark; s->qp[s->nq++] = peak; }
    for (i = 0; i < s->nq; i++) {
        if (s->qm[i] < 3 || weak(s, s->qp[i])) continue;
        if (s->qm[i] < mn) mn = s->qm[i];
        if (s->qm[i] > mx) mx = s->qm[i];
        n++;
    }
    if (!force && s->nq < CW_QUEUE && (n < CW_LOCK || mx < 2 * mn)) return 0;
    if (n == 0) mn = mx = 3;
    s->sh = mn * 16;
    s->lg = mx >= 2 * mn ? mx * 16 : mn * 48;   /* all alike: take them as dots */
    for (it = 0; it < 4 && mx >= 2 * mn; it++) {
        int32_t sa = 0, la = 0, ns = 0, nl = 0, thr = (s->sh + s->lg) / 2;
        for (i = 0; i < s->nq; i++) {
            if (s->qm[i] < 3 || weak(s, s->qp[i])) continue;
            if (s->qm[i] * 16 < thr) { sa += s->qm[i] * 16; ns++; }
            else { la += s->qm[i] * 16; nl++; }
        }
        if (ns) s->sh = sa / ns;
        if (nl) s->lg = la / nl;
    }
    return 1;
}

/* A mark has ended. Returns 0 if it is noise (its gap then continues). */
static int mark_done(cw_t *s, int32_t gap, int32_t mark, int32_t peak)
{
    if (mark < glitch(s)) return 0;
    if (!s->locked) return learn(s, mark, peak, 0) ? 2 : 1;
    if (weak(s, peak)) return 0;
    element(s, gap, mark);
    return 1;
}

/* One block level through the key detector. Returns 2 when learning has
   just finished. */
static int step(cw_t *s, int32_t m)
{
    int32_t span = s->hi - s->lo, on_thr, off_thr;
    int r = 0;
    /* thresholds: between noise and signal level, and at least 6 / 3.5 dB
       above the mean noise level (key down / up); 9.5 / 6 dB while
       learning, when the signal level is not known yet */
    on_thr = s->lo + span / 2;
    off_thr = s->lo + span / 4;
    if (on_thr < 2 * s->lo) on_thr = 2 * s->lo;
    if (off_thr < s->lo + s->lo / 2) off_thr = s->lo + s->lo / 2;
    if (!s->locked) {
        if (on_thr < 3 * s->lo) on_thr = 3 * s->lo;
        if (off_thr < 2 * s->lo) off_thr = 2 * s->lo;
    }

    if (s->on) {
        if (m > s->peak) s->peak = m;
        if (m < off_thr) { s->on = 0; s->pend = s->dur; s->ppeak = s->peak; s->dur = 0; }
    } else if (m > on_thr) {
        if (s->pend) {                                 /* short gap: same mark */
            s->dur += s->pend; s->pend = 0; s->peak = s->ppeak;
        } else {
            s->gap = s->dur; s->dur = 0; s->peak = m;
        }
        s->on = 1;
    } else if (s->pend && s->dur > glitch(s)) {
        r = mark_done(s, s->gap, s->pend, s->ppeak);
        if (r == 0) s->dur += s->gap + s->pend;        /* noise mark */
        s->pend = 0;
    }
    s->dur++;

    if (s->on) {
        if (m > s->hi) s->hi += (m - s->hi) / 2;
        s->hi += (m - s->hi) / 8;
    } else {
        s->lo += (m - s->lo) / 16;
        s->hi -= (s->hi - s->lo) / 128;           /* follow fades */
    }
    return r == 2;
}

/* Learning is done: run the kept levels again, now with the known signal
   level and speed, so that the start is decoded like the rest. */
static void replay(cw_t *s)
{
    int i, n = s->nhist;
    s->locked = 1;
    s->on = 0; s->dur = 0; s->pend = 0; s->gap = 0; s->peak = s->ppeak = 0;
    s->nhist = 0;
    for (i = 0; i < n; i++) step(s, s->hist[i]);
}

void cw_decode(cw_t *s, const int32_t *lvl, int nblk)
{
    int b;
    for (b = 0; b < nblk; b++) {
        int32_t m = lvl[b];
        if (s->started < CW_WARMUP) {          /* noise floor: blocks 4 to 8 */
            if (++s->started > 3) s->lo += m / (CW_WARMUP - 3);
            s->hi = s->lo;
            continue;
        }
        if (s->locked) { step(s, m); continue; }
        s->hist[s->nhist++] = m;
        if (step(s, m) || s->nhist == CW_HIST) {
            if (!s->locked) learn(s, 0, 0, 1);
            replay(s);
        }
    }
}

void cw_finish(cw_t *s)
{
    if (!s->locked && s->nhist) { learn(s, 0, 0, 1); replay(s); }
    if (s->on) { s->pend = s->dur; s->ppeak = s->peak; s->on = 0; s->dur = 0; }
    if (s->pend && s->locked) mark_done(s, s->gap, s->pend, s->ppeak);
    letter(s);
    while (s->nout && s->out[s->nout - 1] == ' ') s->nout--;
    s->out[s->nout] = 0;
}

/* Tone search: Hann-windowed FFT magnitudes, summed over frames. */
void cw_spectrum_add(const int16_t *x, int16_t *work, int32_t *acc)
{
    int n;
    for (n = 0; n < CW_FFT; n++) {
        int32_t c = n < CW_FFT / 2 ? k_twiddle[2 * n] :
                    n == CW_FFT / 2 ? -32768 : k_twiddle[2 * (CW_FFT - n)];
        int32_t w = (32768 - c) >> 1;                /* 0.5 - 0.5 cos, Q15 */
        work[2 * n] = (int16_t)((x[n] * w) >> 15);
        work[2 * n + 1] = 0;
    }
    fft_q15(work, k_twiddle, CW_FFT, CW_FFT_LOG2);
    for (n = 0; n < CW_FFT / 2; n++) {
        int32_t re = work[2 * n], im = work[2 * n + 1];
        int32_t ar = re < 0 ? -re : re, ai = im < 0 ? -im : im;
        acc[n] += ar > ai ? ar + (ai >> 2) + (ai >> 3) : ai + (ar >> 2) + (ar >> 3);
    }
}

/* Strongest bin between lo_hz and hi_hz, refined with a parabola through it
   and its neighbours. Returns 1/16 Hz. */
uint32_t cw_peak(const int32_t *acc, uint32_t rate, uint32_t lo_hz, uint32_t hi_hz)
{
    int k, best = -1, a0 = (int)(lo_hz * CW_FFT / rate), a1 = (int)(hi_hz * CW_FFT / rate);
    int32_t a, b, c, den, d16 = 0;
    if (a0 < 1) a0 = 1;
    if (a1 > CW_FFT / 2 - 2) a1 = CW_FFT / 2 - 2;
    for (k = a0; k <= a1; k++)
        if (best < 0 || acc[k] > acc[best]) best = k;
    a = acc[best - 1]; b = acc[best]; c = acc[best + 1];
    den = a - 2 * b + c;
    if (den < 0) d16 = 8 * (a - c) / den;            /* -8 .. 8 */
    return (uint32_t)((best * 16 + d16) * (int32_t)rate / CW_FFT);
}
