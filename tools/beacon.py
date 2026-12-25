"""Is the beacon GB3NGI heard, and how strong? 144.482 MHz, Slieve Anorra, Co. Antrim, IO65VB.

It repeats every 2 minutes of UTC (qsl.net/gb3ngi): 0:01 JT65b, 0:52 Morse, 1:04 carrier,
1:30 Morse, 1:43 carrier. Seen here 2026-12-25 at 6 to 9 dB under the noise in 500 Hz: too weak
for the ear or for cw.c, but 40 s of carrier show it. It counts as heard only if the carrier is
there in its two parts, gone during JT65b, and JT65b's strongest tone, 229.5 Hz lower, is there
only then: so no other carrier, and no whistle of the dongle, is taken for it.

Input: 781.25 complex samples a second around 144.482 MHz from the DSP (MON_BEACON in
src/monitor.h). Used by radiolog.py. Standard library only."""
import cmath, math, threading, time

RATE, N, CYCLE = 781.25, 2048, 120.0
BIN = RATE / N                                          # Hz: 0.38, 2.6 s
WIDE = 150                                              # Hz: how far off the dongle may be
TONE = 11025 / 4096 * 472 - 1500                        # JT65's synchronising tone, 1270.5 Hz, from the carrier at 1500
CARRIER, JT65 = ((65.5, 89), (104.5, 119)), ((2, 50),)  # s, with room for a clock 1 s off
DRIFT = (-6, -3, 0, 3, 6)                               # bins in 2 minutes: a dongle that warms up
_HANN = [0.5 - 0.5 * math.cos(2 * math.pi * k / N) for k in range(N)]
_TW = {n: [cmath.exp(-2j * math.pi * k / n) for k in range(n // 2)] for n in (2 ** i for i in range(1, 12))}


def fft(x):
    n = len(x)
    if n == 1:
        return x
    a, b = fft(x[::2]), [u * w for u, w in zip(fft(x[1::2]), _TW[n])]
    return [u + v for u, v in zip(a, b)] + [u - v for u, v in zip(a, b)]


def spectrum(x):
    """Power of the bins from -SPAN to SPAN, and of their neighbours taken together."""
    y = fft([a * w for a, w in zip(x, _HANN)])
    p = [abs(y[k]) ** 2 for k in range(-SPAN - 1, SPAN + 2)]
    return [a + b + c for a, b, c in zip(p, p[1:], p[2:])]


SPAN = int((WIDE - TONE) / BIN) + 12                    # TONE is negative
SURE, SAME = 1.9, 1.3                                   # times the noise: see measure()


def measure(x, rest=None):
    """x: the samples of one cycle, from the full even minute. (dB in 500 Hz, Hz off, heard).
    Not heard: (dB of the strongest thing that might be it, None, False). The limits: in 2000 cycles of
    noise none was heard, and a test beacon at -22 dB in 40 of 40, 2026-12-25; see also tests/net_test.py. rest(): between two spectra."""
    def look(parts):
        out = []
        for a, b in parts:
            k = int(a * RATE)
            while k + N <= min(len(x), b * RATE):
                out.append(((k + N / 2) / RATE / CYCLE - 0.5, spectrum(x[k:k + N])))
                k += N // 2
                if rest:
                    rest()
        return out
    on, off = look(CARRIER), look(JT65)
    if len(on) < 10 or len(off) < 20:
        return None

    def mean(spectra, at, d):
        at += SPAN
        return sum(p[at + int(round(d * t))] for t, p in spectra) / len(spectra)
    usual = sorted(sum(p[k] for _, p in on) / len(on) for k in range(0, 2 * SPAN + 1, 2))
    quiet = sorted(sum(p[k] for _, p in off) / len(off) for k in range(0, 2 * SPAN + 1, 2))
    usual, quiet = usual[len(usual) // 2] or 1e-9, quiet[len(quiet) // 2] or 1e-9
    r, at, d = max((mean(on, k, d), k, d) for d in DRIFT for k in range(-int(WIDE / BIN), int(WIDE / BIN) + 1))
    r /= usual
    tone = int(round(TONE / BIN))
    sync = max(mean(off, at + tone + j, d) for j in (-1, 0, 1)) / quiet
    heard = (r > SURE and sync > SAME and mean(off, at, d) / quiet - 1 < 0.4 * (r - 1)
             and mean(on, at + tone, d) / usual - 1 < 0.4 * (r - 1))
    db = 10 * math.log10(max(1e-3, (r - 1) * 3 * BIN / 500))
    return round(db, 1), round(at * BIN, 1) if heard else None, heard
