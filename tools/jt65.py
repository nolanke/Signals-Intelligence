"""JT65B, from the format that K1JT published ("The JT65 Communications Protocol", QEX 2005): 126 symbols of 4096/11025 s. Half of them, in a fixed
pattern, are the synchronising tone; the others one of 64 tones each, 5.38 Hz apart: a Reed-Solomon code (63, 12) of a message of 72 bits.

Input: as for beacon.py, one cycle of 2 minutes at 781.25 samples a second. Standard library only."""
import cmath, math

SYNC = [int(c) for c in "100110001111110101000101100100011100111101101111000110101011001101010100100000011000000011010010110101010011001001000011111111"]
SYMBOL, TONE = 4096 / 11025, 11025 / 4096 * 2          # s, Hz
DATA = [i for i, s in enumerate(SYNC) if not s]
ENOUGH = 26                                             # of the 63 symbols that must be as received: by chance once in a million times

EXP, LOG = [1] * 126, [0] * 64                          # GF(64), x^6 + x + 1
for _i in range(1, 126):
    EXP[_i] = EXP[_i - 1] << 1 ^ (0x43 if EXP[_i - 1] & 32 else 0)
for _i in range(63):
    LOG[EXP[_i]] = _i


def mul(a, b):
    return EXP[LOG[a] + LOG[b]] if a and b else 0


def evaluate(p, x):
    """p: the lowest power first."""
    v = 0
    for c in reversed(p):
        v = mul(v, x) ^ c
    return v


GEN = [1]                                               # its roots: the powers 3 to 53
for _i in range(3, 54):
    GEN = [(GEN[k - 1] if k else 0) ^ (mul(GEN[k], EXP[_i % 63]) if k < len(GEN) else 0) for k in range(len(GEN) + 1)]


def encode(message):
    """12 symbols to a word of 63, the coefficient of x^k at k: 51 check symbols, then the message."""
    r = [0] * 51
    for m in reversed(message):
        f = m ^ r[-1]
        r = [(r[k - 1] if k else 0) ^ mul(GEN[k], f) for k in range(51)]
    return r + list(message)


def correct(word, erased):
    """word: 63 symbols, the coefficient of x^k at k; erased: places not to trust. The corrected word, or None."""
    synd = [evaluate(word, EXP[(3 + i) % 63]) for i in range(51)]
    if not any(synd):
        return list(word)
    lam = [1]                                           # erasures first, then Berlekamp and Massey
    for e in erased:
        lam = [(lam[k] if k < len(lam) else 0) ^ (mul(lam[k - 1], EXP[e]) if k else 0) for k in range(len(lam) + 1)]
    b, L = list(lam), len(erased)
    for r in range(len(erased), 51):
        d = 0
        for i in range(min(len(lam), r + 1)):
            d ^= mul(lam[i], synd[r - i])
        b = [0] + b
        if d:
            n = max(len(lam), len(b))
            t = [(lam[k] if k < len(lam) else 0) ^ (mul(d, b[k]) if k < len(b) else 0) for k in range(n)]
            if 2 * L <= r + len(erased):
                L = r + 1 + len(erased) - L
                inv = EXP[(63 - LOG[d]) % 63]
                b = [mul(v, inv) for v in lam]
            lam = t
    while lam and not lam[-1]:
        lam.pop()
    where = [k for k in range(63) if evaluate(lam, EXP[(63 - k) % 63]) == 0]
    if len(where) != len(lam) - 1:
        return None
    omega = [0] * 51
    for i, a in enumerate(lam):
        for j in range(51 - i):
            omega[i + j] ^= mul(a, synd[j])
    out = list(word)
    for k in where:
        x = EXP[(63 - k) % 63]
        den = 0
        for i in range(1, len(lam), 2):                 # the derivative
            den ^= mul(lam[i], EXP[LOG[x] * (i - 1) % 63])
        if not den:
            return None
        # Forney, the first root being the power 3: times X^(1 - 3)
        out[k] ^= mul(mul(evaluate(omega, x), EXP[(63 - LOG[den]) % 63]), EXP[LOG[x] * 2 % 63])
    return out if not any(evaluate(out, EXP[(3 + i) % 63]) for i in range(51)) else None


LETTERS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ "
TEXT = LETTERS[:36] + " +-./?"
NBASE, NGBASE = 37 * 36 * 10 * 27 ** 3, 180 * 180


def call(n):
    if n >= NBASE:
        n -= NBASE
        return "CQ" if n == 1 else "QRZ" if n == 2 else "CQ %03d" % (n - 3) if 3 <= n < 1003 else "DE" if n == 267796945 - NBASE else None
    s = ""
    for base, chars in ((27, LETTERS[10:]), (27, LETTERS[10:]), (27, LETTERS[10:]), (10, LETTERS), (36, LETTERS), (37, LETTERS)):
        n, k = divmod(n, base)
        s = chars[k] + s
    s = s.strip()
    return "3DA0" + s[3:] if s[:3] == "3D0" else "3X" + s[1:] if s[:1] == "Q" and s[1:2].isalpha() else s


def grid(n):
    if n < NGBASE:
        lon, lat = n // 180 * 2 - 180 + 2, n % 180 - 90             # degrees west; the square's south-west corner
        lon = 180 - lon
        lat += 90
        return "%c%c%d%d" % (65 + lon // 20, 65 + lat // 10, lon % 20 // 2, lat % 10)
    n -= NGBASE
    return "" if n == 1 else "-%02d" % (n - 1) if n <= 31 else "R-%02d" % (n - 31) if n <= 61 else {62: "RO", 63: "RRR", 64: "73"}.get(n)


def text(m):
    """What 12 symbols say, or None."""
    v = 0
    for s in m:
        v = v << 6 | s
    a, b, g = v >> 44, v >> 16 & 0xFFFFFFF, v & 0xFFFF
    if g & 0x8000:                                      # 13 characters
        g = (g & 0x7FFF) | (a & 1) << 15 | (b & 1) << 16
        s = ""
        for n in (a >> 1, b >> 1):
            t = ""
            for _ in range(5):
                n, k = divmod(n, 42)
                t = TEXT[k] + t
            s += t
        t = ""
        for _ in range(3):
            g, k = divmod(g, 42)
            t = TEXT[k] + t
        return (s + t).strip()
    parts = call(a), call(b), grid(g)
    return None if None in parts else " ".join(p for p in parts if p)


def gray(n):
    """The number whose Gray code is n."""
    r = 0
    while n:
        r ^= n
        n >>= 1
    return r


def place(i):
    """Where in the 63 symbols as sent the symbol i of the word is: written by rows of 7, sent by columns."""
    return i % 7 * 9 + i // 7


def tones(message):
    """The 126 tones as sent: 0 the synchronising one, 2 to 65 the others."""
    sent = [0] * 63
    for i, v in enumerate(encode(message)):
        sent[place(i)] = 2 + (v ^ v >> 1)
    sent = iter(sent)
    return [0 if s else next(sent) for s in SYNC]


def decode(x, near, rate, rest=None):
    """x: samples from the full minute; near: Hz of the synchronising tone, within 1.5 Hz. {"text", "same": symbols of the 63 that were right,
    "snr": dB in 2500 Hz, "hz", "dt": s after 1 s}, or None."""
    n, best = int(SYMBOL * rate), (0.0, 0.0, 0.0)
    for f in range(-3, 4):
        hz = near + f / 2
        w, v, c, turn = cmath.exp(-2j * math.pi * hz / rate), 0j, [0j], 1 + 0j
        for s in x[:int(50 * rate)]:
            v += s * turn
            turn *= w
            c.append(v)
        for t in range(0, 61):                          # it begins 0 to 3 s after the minute
            at = [int(round((t / 20 + i * SYMBOL) * rate)) for i in range(126)]
            p = [abs(c[k + n] - c[k]) ** 2 if k + n < len(c) else 0.0 for k in at]
            best = max(best, (sum(v if s else -v for v, s in zip(p, SYNC)) / (sum(p) or 1), t / 20, hz))
        if rest:
            rest()
    _, start, hz = best
    power = receive(x, hz, start, rate, rest)
    first = [max(range(64), key=p.__getitem__) for p in power]
    trust = [p[k] / (sum(p) - p[k] + 1e-9) for p, k in zip(power, first)]
    word = [gray(first[place(i)]) for i in range(63)]
    worst = sorted(range(63), key=lambda i: trust[place(i)])
    for erased in (0, 12, 22, 30, 36, 40):
        out = correct(word, worst[:erased])
        if out:
            same = sum(a == b for a, b in zip(out, word))
            said = text(out[51:]) if same >= ENOUGH else None
            if said:
                sent = [0] * 63
                for i, v in enumerate(out):
                    sent[place(i)] = v ^ v >> 1
                noise = sum(sum(p) - p[k] for p, k in zip(power, sent)) / 63 / 63
                signal = sum(p[k] for p, k in zip(power, sent)) / 63 - noise
                return {"text": said, "same": same, "snr": round(10 * math.log10(max(signal, 1e-9) / noise / SYMBOL / 2500)), "hz": round(hz, 1), "dt": round(start - 1, 2)}
    return None


def receive(x, sync, start, rate, rest=None):
    """x: samples; sync: Hz of the synchronising tone; start: s. The power of the 64 tones in the 63 symbols, and the mean of noise."""
    out, n = [], int(SYMBOL * rate)
    for i in DATA:
        k = int(round((start + i * SYMBOL) * rate))
        p = x[k:k + n]
        row = []
        for t in range(64):
            w, v = cmath.exp(-2j * math.pi * (sync + (t + 2) * TONE) / rate), 0j
            for s in reversed(p):
                v = v * w + s
            row.append(abs(v) ** 2)
        out.append(row)
        if rest:
            rest()
    return out
