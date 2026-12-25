/* SSTV pictures in a recording, with the receiver of MMSSTV (third_party/mmsstv).
   Runs on the PC: tools/sstv.py starts it. C++11, like the library.
   sstv_rx <samples per second> < 16-bit mono samples > pictures
   For each picture one line, "mode width rows start seconds sync header", then rows * width * 3
   bytes RGB. start: seconds into the recording; sync: lines with a sync pulse, %; header: 1 = the
   picture began with its header, 0 = its beginning was missed.
   sstv_rx -tx <mode> <samples per second> <RGB file> <seconds to leave out> > samples: for tests.

   The library starts on the header only, and at times on voice or noise. Here every line sync, a
   short 1200 Hz tone at a fixed interval, is looked at as well: a start without it is dropped, and
   a picture whose header was lost in a fade is found by it. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <algorithm>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include "sstv_decoder.h"

/* All modes but AVT 90, which has no line sync, and the narrow ones, which the library finds only
   when told. The space station uses PD120 and PD180. T: seconds from sync to sync; rows of the
   picture in that time; W: seconds of the pulse. */
static const struct { sstv_mode_t mode; double T; int rows; double W; } MODES[] = {
    { SSTV_BW8, 0.06689709, 2, 0.006 }, { SSTV_BW12, 0.100, 2, 0.006 }, { SSTV_R36, 0.150, 1, 0.009 }, { SSTV_R24, 0.200, 2, 0.006 },
    { SSTV_MARTIN2, 0.226798, 1, 0.004862 }, { SSTV_SC2_60, 0.2403846, 1, 0.005 }, { SSTV_SCOTTIE2, 0.277692, 1, 0.009 },
    { SSTV_MR73, 0.2863, 1, 0.009 }, { SSTV_R72, 0.300, 1, 0.009 }, { SSTV_MR90, 0.3523, 1, 0.009 }, { SSTV_ML180, 0.3633, 1, 0.009 },
    { SSTV_PD50, 0.388160, 2, 0.020 }, { SSTV_P3, 0.409375, 1, 0.005208 }, { SSTV_SCOTTIE1, 0.42822, 1, 0.009 },
    { SSTV_MARTIN1, 0.446446, 1, 0.004862 }, { SSTV_MR115, 0.4503, 1, 0.009 }, { SSTV_SC2_120, 0.47552248, 1, 0.005 },
    { SSTV_ML240, 0.4833, 1, 0.009 }, { SSTV_PD120, 0.508480, 2, 0.020 }, { SSTV_MR140, 0.5483, 1, 0.009 }, { SSTV_ML280, 0.5653, 1, 0.009 },
    { SSTV_MP73, 0.570, 2, 0.009 }, { SSTV_P5, 0.6140625, 1, 0.007813 }, { SSTV_ML320, 0.6453, 1, 0.009 }, { SSTV_MR175, 0.6843, 1, 0.009 },
    { SSTV_PD90, 0.703040, 2, 0.020 }, { SSTV_SC2_180, 0.7110437, 1, 0.005 }, { SSTV_PD180, 0.754240, 2, 0.020 }, { SSTV_PD160, 0.804416, 2, 0.020 },
    { SSTV_P7, 0.81875, 1, 0.010417 }, { SSTV_MP115, 0.902, 2, 0.009 }, { SSTV_PD290, 0.937280, 2, 0.020 }, { SSTV_PD240, 1.000, 2, 0.020 },
    { SSTV_SCOTTIEX, 1.0503, 1, 0.009 }, { SSTV_MP140, 1.090, 2, 0.009 }, { SSTV_MP175, 1.370, 2, 0.009 } };
static const int NMODES = sizeof MODES / sizeof MODES[0];
static const double LOOK = 12.0, CLEAR = 3.5;       /* seconds looked at; how far sync stands out */

static double fs;
static std::vector<float> x, sync_;                 /* the samples; share of 1200 Hz in them, 0 to 1 */

static void find_sync()
{
    size_t n = x.size(), i, L = (size_t)(0.005 * fs), P = (size_t)(0.05 * fs);
    std::vector<double> c(n + 1), s(n + 1), e(n + 1);
    for (i = 0; i < n; i++) {
        double w = 2 * 3.14159265358979 * fmod(1200.0 * (double)i / fs, 1.0);
        c[i + 1] = c[i] + x[i] * cos(w);
        s[i + 1] = s[i] + x[i] * sin(w);
        e[i + 1] = e[i] + (double)x[i] * x[i];
    }
    sync_.assign(n, 0);
    for (i = P; i + P < n; i++) {
        double a = (c[i + L / 2] - c[i - L / 2]) / L, b = (s[i + L / 2] - s[i - L / 2]) / L, p = (e[i + P] - e[i - P]) / (2 * P);
        sync_[i] = p > 100 ? (float)std::min(1.5, 2 * (a * a + b * b) / p) : 0;
    }
}

/* How far the sync stands out when the samples from a on are laid over each other every T
   seconds: 1 is not at all. at: the middle of the first pulse. */
static double contrast(size_t a, int m, size_t *at)
{
    double T = MODES[m].T, look = std::min(LOOK, 0.8 * sstv_get_mode_info(MODES[m].mode)->duration_sec);
    static const int BINS = 128;
    double sum[BINS] = { 0 }, all = 0, best = 0;
    int num[BINS] = { 0 }, i, top = 0;
    size_t k, end = std::min(sync_.size(), a + (size_t)(look * fs)), used = 0;
    if (end < a + (size_t)(0.6 * look * fs)) return 0;
    for (k = a; k < end; k += 4) {
        double f = (double)(k - a) / (T * fs);
        i = (int)((f - floor(f)) * BINS) % BINS;
        sum[i] += sync_[k];
        num[i]++;
        all += sync_[k];
        used++;
    }
    for (i = 0; i < BINS; i++) {
        double v = num[i] ? sum[i] / num[i] : 0;
        if (v > best) { best = v; top = i; }
    }
    if (at) *at = a + (size_t)((top + 0.5) / BINS * T * fs);
    return all > 0 && best > 0.25 ? best / (all / used + 0.03) : 0;
}

static int index_of(int mode)
{
    for (int i = 0; i < NMODES; i++) if (MODES[i].mode == mode) return i;
    return -1;
}

/* The mode whose interval shows the sync best; -1: none does. */
static int guess(size_t a, size_t *at)
{
    double c[NMODES], best = 0;
    size_t p[NMODES];
    int i;
    for (i = 0; i < NMODES; i++) { c[i] = contrast(a, i, &p[i]); best = std::max(best, c[i]); }
    if (best < CLEAR) return -1;
    for (i = 0; c[i] < 0.85 * best; i++) { }        /* the shortest: twice the interval fits as well */
    *at = p[i];
    return i;
}

/* Is there a sync pulse within 12 ms of t? Its middle, or 0. */
static size_t pulse(double t)
{
    size_t k, r = (size_t)(0.012 * fs), top = 0, from = t > (double)r ? (size_t)t - r : 0;
    for (k = from; k < (size_t)t + r && k < sync_.size(); k++) if (!top || sync_[k] > sync_[top]) top = k;
    return top && sync_[top] > 0.35f ? top : 0;
}

/* Writes the picture if its sync was there. first: the middle of a sync pulse. Returns where it ends. */
static size_t put(sstv_decoder_t *dec, int m, size_t first, int header)
{
    sstv_image_t im;
    double T = MODES[m].T * fs, t = (double)first;
    int lines, seen = 0, last = 0, i;
    if (sstv_decoder_get_image(dec, &im)) return first;
    lines = (int)im.height / MODES[m].rows;
    for (i = 0; i < lines && t < (double)sync_.size(); i++, t += T) {
        size_t top = pulse(t);
        if (top) {
            seen++;
            last = i + 1;
            t += 0.1 * ((double)top - t);           /* the other clock is not quite ours */
        }
    }
    if (last >= 16 && seen >= last / 3) {
        int rows = last * MODES[m].rows;
        printf("%s\t%u\t%d\t%u\t%.1f\t%.1f\t%d\t%d\n", sstv_get_mode_info(MODES[m].mode)->name, (unsigned)im.width, rows, (unsigned)im.height,
               (double)first / fs, last * MODES[m].T, 100 * seen / last, header);
        for (i = 0; i < rows; i++) fwrite(im.pixels + (size_t)i * im.stride, 3, im.width, stdout);
        return first + (size_t)(last * T);
    }
    return first;
}

/* From a sync pulse on, without a header, as far as `end`. */
static size_t from_sync(int m, size_t at, size_t end)
{
    sstv_decoder_t *dec = sstv_decoder_create(fs);
    size_t k, lead, step = (size_t)(fs / 50), half = (size_t)(0.5 * MODES[m].W * fs);
    sstv_rx_status_t st = SSTV_RX_NEED_MORE;
    double T = MODES[m].T * fs;
    int mode = MODES[m].mode;
    if (!dec) return at;
    /* The look may have begun before the signal: go to where four of five lines have sync. */
    while (at + (size_t)(5 * T) < end) {
        int i, n = 0;
        for (i = 0; i < 5; i++) n += pulse((double)at + i * T) != 0;
        if (n >= 4 && pulse((double)at)) break;
        at += (size_t)T;
    }
    sstv_decoder_set_vis_enabled(dec, 0);
    sstv_decoder_set_mode_hint(dec, MODES[m].mode);
    /* Without a header it takes the first 30 ms for a stop bit, and for Scottie, whose sync is in
       the middle of the line, also the part before that. */
    lead = (size_t)((0.030 + (mode == SSTV_SCOTTIE1 ? 0.28848 : mode == SSTV_SCOTTIE2 ? 0.188128 : mode == SSTV_SCOTTIEX ? 0.7032 : 0)) * fs) + half;
    if (at < lead) {
        std::vector<float> none(lead - at, 0.0f);
        sstv_decoder_feed(dec, &none[0], none.size());
    }
    for (k = at < lead ? 0 : at - lead; k < end && st != SSTV_RX_IMAGE_READY; k += step) st = sstv_decoder_feed(dec, &x[k], std::min(step, end - k));
    if (st != SSTV_RX_IMAGE_READY) sstv_decoder_finish(dec);
    at = put(dec, m, at, 0);
    sstv_decoder_free(dec);
    return at;
}

/* Pictures without a header between a and end. */
static void between(size_t a, size_t end)
{
    size_t at, hop = (size_t)(3 * fs), to;
    while (a + (size_t)(LOOK * fs) < end) {
        int m = guess(a, &at);
        if (m < 0) { a += hop; continue; }
        to = from_sync(m, at, end);
        a = to > a + hop ? to : a + hop;
    }
}

static void receive()
{
    sstv_decoder_t *dec = sstv_decoder_create(fs);
    size_t k, step = (size_t)(fs / 50), done = 0, first = 0;
    int m = -1, busy = 0;
    if (!dec) exit(1);
    for (k = 0; k < x.size(); k += step) {
        sstv_decoder_state_t s;
        sstv_rx_status_t st = sstv_decoder_feed(dec, &x[k], std::min(step, x.size() - k));
        if (!busy && !sstv_decoder_get_state(dec, &s) && s.total_lines > 0 && s.current_mode < SSTV_MODE_COUNT) {
            m = index_of(s.current_mode);           /* it says that it found a header: is there sync? */
            if (m < 0 || contrast(k, m, &first) < CLEAR) { sstv_decoder_reset(dec); continue; }
            busy = 1;
            between(done, k > (size_t)fs ? k - (size_t)fs : 0);
        }
        if (busy && (st == SSTV_RX_IMAGE_READY || k + step >= x.size())) {
            if (st != SSTV_RX_IMAGE_READY) sstv_decoder_finish(dec);
            done = put(dec, m, first, 1);
            sstv_decoder_reset(dec);
            busy = 0;
        }
    }
    sstv_decoder_free(dec);
    between(done, x.size());
}

static int transmit(char **v)
{
    int mode = sstv_find_mode_by_name(v[2]);
    sstv_encoder_t *enc = mode < 0 ? NULL : sstv_encoder_create((sstv_mode_t)mode, atof(v[3]));
    const sstv_mode_info_t *info = mode < 0 ? NULL : sstv_get_mode_info((sstv_mode_t)mode);
    FILE *f = fopen(v[4], "rb");
    float b[1024];
    size_t n, i, skip = (size_t)(atof(v[5]) * atof(v[3]));
    if (!enc || !f) return 1;
    std::vector<uint8_t> rgb(info->width * info->height * 3);
    if (fread(&rgb[0], 1, rgb.size(), f) != rgb.size()) return 1;
    fclose(f);
    sstv_image_t im = sstv_image_from_rgb(&rgb[0], info->width, info->height);
    if (sstv_encoder_set_image(enc, &im)) return 1;
    while ((n = sstv_encoder_generate(enc, b, 1024)) > 0) {
        for (i = 0; i < n; i++) {
            int16_t s = (int16_t)(b[i] * 10000);
            if (skip) skip--;
            else fwrite(&s, 2, 1, stdout);
        }
    }
    sstv_encoder_free(enc);
    return 0;
}

int main(int c, char **v)
{
    int16_t b[4096];
    size_t n;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    if (c == 6 && !strcmp(v[1], "-tx")) return transmit(v);
    if (c != 2 || (fs = atof(v[1])) < 6000) return 2;
    while ((n = fread(b, 2, 4096, stdin)) > 0) x.insert(x.end(), b, b + n);
    if (x.size() < (size_t)(5 * fs)) return 0;
    {   /* A Doppler shift is a steady offset after the FM detector: take it out. */
        double mean = 0, a = 1 - exp(-2 * 3.14159265358979 * 30 / fs);
        for (n = 0; n < (size_t)fs; n++) mean += x[n] / fs;
        for (n = 0; n < x.size(); n++) { mean += a * (x[n] - mean); x[n] -= (float)mean; }
    }
    find_sync();
    receive();
    return 0;
}
