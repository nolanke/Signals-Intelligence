"""Meteors that reflect the beacon GB3NGI: for some tenths of a second its carrier has a second one beside it, up to 80 Hz off as the
wind takes the trail along, or is itself much stronger. Not counted: bursts of noise over the whole slice (0.3 to 0.7 s long, many each hour
here on 2026-12-26, as strong as any meteor), fading, which takes seconds, and lines that last, see aircraft.py.

Input: as for beacon.py, one cycle of 2 minutes. Only the plain carrier is used, 38 s of the 120. Standard library only."""
import math
import beacon as B

N, HOP = 128, 32                                        # 0.16 s, 6.1 Hz; every 41 ms
BIN, STEP = B.RATE / N, HOP / B.RATE
BESIDE, ITSELF, WIDE = 12.0, 6.0, 1.5                   # times the noise; times the carrier 1 s before and after; level of the whole slice, times the usual
NEAR, FAR, LONG = 2, 13, 37                             # bins from the carrier; frames: 1.5 s
_HANN = [0.5 - 0.5 * math.cos(2 * math.pi * k / N) for k in range(N)]


def pings(x, hz, rest=None):
    """x: the samples of one cycle, hz: where the beacon is. [{"at": s in the cycle, "ms": length, "hz": from the beacon, "db": over the noise in 6 Hz}]"""
    out, turn = [], [complex(math.cos(a), -math.sin(a)) for a in (2 * math.pi * hz * k / B.RATE for k in range(N))]
    w = [t * h for t, h in zip(turn, _HANN)]            # the carrier comes to bin 0; its phase does not matter
    for a, b in B.CARRIER:
        f = []
        for k in range(int(a * B.RATE), min(len(x), int(b * B.RATE)) - N + 1, HOP):
            y = B.fft([u * v for u, v in zip(x[k:k + N], w)])
            f.append([abs(v) ** 2 for v in y[-FAR - 1:] + y[:FAR + 2]] + [sorted(abs(v) ** 2 for v in y[30:98])[34]])       # -FAR-1 to FAR+1, then the noise far off
            if rest and len(f) % 16 == 0:
                rest()
        if len(f) < 3 * LONG:
            continue
        usual = sorted(p[-1] for p in f)[len(f) // 2] or 1e-9
        loud = [p[-1] > WIDE * usual for p in f]
        bad = [any(loud[max(0, i - 5):i + 6]) for i in range(len(f))]
        noise, c = usual * 1.443, FAR + 1
        level = [[(p[j] + q[j] + r[j]) / 3 for j in range(2 * FAR + 3)] for p, q, r in zip(f, f[1:], f[2:])]        # 0.24 s
        self_ = [sum(p[c - 1:c + 2]) for p in level]
        found = []
        for i, p in enumerate(level):
            if any(bad[i:i + 3]):
                continue
            j = max((j for j in range(2 * FAR + 3) if abs(j - c) > NEAR), key=p.__getitem__)
            # Beside it, and no line that lasts.
            if p[j] > BESIDE * noise and max(level[max(0, i - LONG)][j], level[min(len(level) - 1, i + LONG)][j]) < p[j] / 4:
                found.append((p[j] / noise, i, j))
            before, after = sorted(self_[max(0, i - LONG):max(0, i - 8)]), sorted(self_[i + 9:i + LONG + 1])
            if len(before) > 15 and len(after) > 15 and self_[i] > ITSELF * max(before[-1], after[-1]) and self_[i] > 3 * BESIDE * noise:
                found.append((self_[i] / noise, i, c))
        while found:
            v, i, j = max(found)
            row = [p[j] for p in level]
            s = e = i
            while s > 0 and row[s - 1] > row[i] / 4:
                s -= 1
            while e < len(row) - 1 and row[e + 1] > row[i] / 4:
                e += 1
            found = [q for q in found if q[1] < s - 8 or q[1] > e + 8]
            if e - s < LONG:
                out.append({"at": round(a + (i + 2) * STEP, 1), "ms": int((e - s + 1) * STEP * 1000), "hz": round((j - c) * BIN), "db": round(10 * math.log10(v))})
    return sorted(out, key=lambda e: e["at"])
