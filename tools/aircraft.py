"""Aircraft that reflect the beacon GB3NGI: beside its carrier stands a second, weaker one, off by the Doppler shift. That falls all
the time, for the way over an aircraft on a straight course is a convex function of time: above the carrier before it
crosses the line between the beacon and here, below it afterwards. Seen here 2026-12-26: 13 to 18 dB under the carrier, -0.15 to -0.3 Hz/s.

Input: as for beacon.py, one cycle of 2 minutes. Only the two parts with a plain carrier are used, 38 s of the 120. Standard library only."""
import math, statistics
import beacon as B

N, HOP = 1024, 256                                      # 1.3 s, 0.76 Hz
BIN = B.RATE / N
NEAR, FAR, EDGE = 5.5, 260, 340                         # Hz from the carrier: its own keying below; 2 v / wavelength of an airliner above; what is looked at
SLOPES = [-k / 20 for k in range(-20, 41)]              # Hz/s. Rising ones only to know them: they are not aircraft
STEEP = 0.05                                            # Hz/s: the most that may be a falling one, measured badly
SURE, WEAK, CAP = (2.45, 2.9), (2.0, 2.35), 12          # times the noise along the line, in the long and the short part. SURE: noise alone does that once in 50000
                                                        # cycles (1200 simulated, 2026-12-26: 2.24 and 2.55 at most); WEAK: enough where an aircraft is expected
SAME, WAIT = 6, 270                                     # Hz and s: a line that goes on is the same aircraft
_HANN = [0.5 - 0.5 * math.cos(2 * math.pi * k / N) for k in range(N)]


def frames(x, a, b, mid, rest=None):
    """The power around bin mid, in parts of the noise, every 0.33 s from a to b seconds."""
    out, e = [], int(EDGE / BIN)
    for k in range(int(a * B.RATE), min(len(x), int(b * B.RATE)) - N + 1, HOP):
        y = B.fft([v * w for v, w in zip(x[k:k + N], _HANN)])
        p = [abs(y[j]) ** 2 for j in range(mid - e, mid + e + 1)]
        noise = statistics.median(p) * 1.443 or 1e-9
        out.append([v / noise for v in p])
        if rest:
            rest()
    return out


def lines(f, sure, rest=None):
    """[(strength, Hz from the carrier in the middle, Hz/s)] of straight lines in frames(), the strongest first."""
    n, e, out, known = len(f), int(EDGE / BIN), [], []
    f, half = [[min(v, CAP) for v in p] for p in f], (len(f) - 1) / 2 * HOP / B.RATE
    lo, hi = e - int(FAR / BIN), e + int(FAR / BIN) + 1
    sums = {}
    for s in SLOPES:
        at = [int(round(s * (k - (n - 1) / 2) * HOP / B.RATE / BIN)) for k in range(n)]
        sums[s] = [v / n for v in map(sum, zip(*[p[lo + d:hi + d] for p, d in zip(f, at)]))]
        if rest:
            rest()
    clear = lambda hz, s: min(abs(hz - s * half), abs(hz + s * half)) > NEAR and (hz - s * half) * (hz + s * half) > 0
    all = sorted(((v, (i + lo - e) * BIN, s) for s, row in sums.items() for i, v in enumerate(row) if v > sure and clear((i + lo - e) * BIN, s)), reverse=True)
    for v, hz, s in all:
        ends = lambda h, r: [hz + s * t - h - r * t for t in (-half, half)]
        if any(min(map(abs, d)) < 6 or d[0] * d[1] < 0 for d in (ends(h, r) for h, r in known)):
            continue                                    # another reading of a stronger line, or across it
        known.append((hz, s))
        i = int(round((-hz) / BIN)) + e - lo
        if s > STEEP or max((sums[-s] if -s in sums else sums[0.0])[max(0, i - 2):i + 3]) - 1 > 0.5 * (v - 1):
            continue                                    # rising, or the same on the other side: hum on the carrier
        out.append((v, hz, s))
    return out[:5]


def echoes(x, hz, rest=None):
    """x: the samples of one cycle, hz: where the beacon is, from beacon.measure(). [{"at": s in the cycle, "doppler": Hz, "drift": Hz/s, "db": from the carrier, "sure"}]"""
    out, off, near = [], None, int(round(hz / BIN))
    for (a, b), sure, weak in zip(B.CARRIER, SURE, WEAK):
        f, e = frames(x, a, b, near, rest), int(EDGE / BIN)
        if len(f) < 10:
            continue
        mean = [sum(p[e + d] for p in f) for d in range(-4, 5)]
        d = mean.index(max(mean)) - 4                   # the dongle drifts by a Hz or two in a cycle
        if d:
            f = [p[d:] + p[:d] for p in f]
        full = sum(sum(p[e - 1:e + 2]) for p in f) / len(f)
        for v, h, s in lines(f, weak, rest):
            if off is None:
                off = frames(x, *B.JT65[0], near, rest)
            i = e + d + int(round(h / BIN))
            if max(sum(p[j] for p in off) / len(off) for j in (i - 1, i, i + 1)) - 1 > 0.4 * (v - 1):
                continue                                # there without the carrier: a whistle
            out.append({"at": round((a + b) / 2, 1), "doppler": round(h, 1), "drift": s, "db": round(10 * math.log10(2 * (v - 1) / max(full, 1e-9))), "sure": v > sure})
    return out


def goes_on(tracks, t, e):
    """The number of the aircraft whose line e, seen at t (s), goes on, or None. tracks: [(number, t, doppler, drift)], where each was seen last."""
    all = [(abs(d + r * (t - s) - e["doppler"]), n) for n, s, d, r in tracks if 0 < t - s <= WAIT and abs(d + r * (t - s) - e["doppler"]) < SAME + 0.1 * (t - s)]
    return min(all)[1] if all else None
