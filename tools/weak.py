"""Weak carriers on the inputs of the repeaters: lines in the spectra of src/weak.c, about 20 dB weaker than the squelch needs.
Made for a bare carrier. Speech or music spreads a signal over the channel, and then the squelch is as good. Standard library only."""

BINS, HZ, PERIOD = 400, 5000 / 512, 16                  # Hz a step; blocks a spectrum
LEVEL = [2 ** (v >> 3) * (1 + ((v & 7) + 0.5) / 8) for v in range(256)]         # what a byte stands for
UNIT = 8 * 2048 * 2.0 ** 28                              # a carrier at full scale
FOUND, STAYS = 3.7, 2.0                                 # times the noise: mean of two spectra to begin, and each one to go on. Noise alone, simulated 2026-12-26: at
                                                        # 3.0 60 times a day in 8 channels, and 2.3 times fewer for each 0.1 more: here about once a week
EDGE, MISS, LONGEST = 195, 3, 4400                      # steps to both sides; spectra it may be gone; spectra after which it is the dongle's: 30 min
SLOW = 1 / 400                                          # the usual level of a step: over 2 to 3 minutes


class Weak:
    """One channel."""
    def __init__(self, dead=0):
        """dead: Hz to both sides of 0 not to look at, where the dongle's own offset is."""
        self.dead, self.usual, self.n, self.old, self.now = dead, [1.0] * BINS, 0, None, None

    def add(self, block, spec):
        """spec: BINS bytes. Returns a carrier that has ended, or None: {"block", "blocks": length, "hz", "power": of full scale}."""
        p = [LEVEL[v] for v in spec]
        noise = sorted(p)[BINS // 2] * 1.06             # the mean of noise is that much over its middle value
        r = [v / noise for v in p]
        out, e = None, self.now
        if self.old and block - self.old[0] != PERIOD:  # some are missing
            self.old = None
            if e:
                out, self.now, e = self.end(), None, None
        if e:
            k = max(range(max(1, e["at"] - 4), min(BINS - 1, e["at"] + 5)), key=r.__getitem__)
            if r[k] > STAYS:
                self.seen(e, k, p, noise, block)
            else:
                e["gone"] += 1
            if e["gone"] >= MISS or e["n"] >= LONGEST:
                if e["n"] >= LONGEST:
                    self.usual = [max(1.0, v) for v in r]
                out, self.now = self.end(), None
        elif self.old and self.n > 15:
            was = self.old[1]
            two = [(a + b) / 2 / max(1.0, u) for a, b, u in zip(was, r, self.usual)]
            k = max((i for i in range(BINS // 2 - EDGE, BINS // 2 + EDGE + 1) if abs(i - BINS // 2) * HZ >= self.dead), key=two.__getitem__)
            if two[k] > FOUND and max(was[k - 1:k + 2]) > STAYS and max(r[k - 1:k + 2]) > STAYS and max(self.usual[k - 2:k + 3]) < 0.5 * two[k]:
                self.now = {"block": block - 2 * PERIOD, "n": 1, "gone": 0, "at": k, "hz": 0.0, "power": 0.0, "most": 0.0}
                self.seen(self.now, k, p, noise, block)
        if not self.now:                                # a long carrier must not become usual while it is one
            f = max(SLOW, 1 / (self.n + 1))
            self.usual = [u + f * ((min(v, 4 * u) if self.n > 15 else v) - u) for u, v in zip(self.usual, r)]
            self.n += 1
        self.old = block, r
        return out

    @staticmethod
    def seen(e, k, p, noise, block):
        near = [max(0.0, v - noise) for v in p[k - 1:k + 2]]
        s = sum(near) or 1.0
        e["hz"] += s * (k - BINS // 2 + (near[2] - near[0]) / s) * HZ
        e["power"] += s
        e["most"] = max(e["most"], s / 1.5 / UNIT)      # a line and its two neighbours have 1.5 times the line
        e.update(at=k, n=e["n"] + 1, gone=0, last=block)

    def end(self):
        e = self.now
        return {"block": e["block"], "blocks": e["last"] - e["block"], "hz": e["hz"] / e["power"], "power": e["most"]}
