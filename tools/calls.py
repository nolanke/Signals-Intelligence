"""Calls of analogue radios on the FM channels, found by src/calls.c on core 3 of the DSP (DCS codes, DTMF digits, the
1750 Hz tone), and what tells one transmitter from another."""
import cmath, math

BLOCK_S, HZ = 0.0256, 25000 / 131072                    # of the audio: 320 samples at 12.5 kS/s, Hz per step
DTMF, BURST, DCS, DIGITS = 10, 17500, 32768, "0123456789ABCD*#"         # as in src/rxlink.h
STANDARD = [int(c, 8) for c in """023 025 026 031 032 036 043 047 051 053 054 065 071 072 073 074 114 115 116 122 125 131 132 134 143 145 152
    155 156 162 165 172 174 205 212 223 225 226 243 244 245 246 251 252 255 261 263 265 266 271 274 306 311 315 325 331 332 343 346 351 356
    364 365 371 411 412 413 423 431 432 445 446 452 454 455 462 464 465 466 503 506 516 523 526 532 546 565 606 612 624 627 631 632 654 662
    664 703 712 723 731 732 734 743 754""".split()]


def word(code):
    """The 23 bits that are repeated, bit 0 first: the code, 100 and the check bits of the Golay code."""
    r = (0x800 | code) << 11
    for i in range(22, 10, -1):
        if r >> i & 1:
            r ^= 0xC75 << (i - 11)
    return r << 12 | 0x800 | code


def alike(w):
    """The least of the codes that these bits can be read as, for it is not known where the word begins; or None."""
    turns = [(w >> i | w << (23 - i)) & 0x7FFFFF for i in range(23)]
    return min((t & 511 for t in turns if t >> 9 & 7 == 4), default=None)


USUAL = {alike(word(c)): c for c in reversed(STANDARD)}


def dcs(code):
    """A code from dcs_look() as radios call it. (Upside down it would be another: see inverted().)"""
    return "%03o" % USUAL.get(code, code)


def inverted(name):
    """The code that gives the same signal when the radio turns it upside down (I or R instead of N), or None."""
    code = alike(word(int(name, 8)) ^ 0x7FFFFF)
    return None if code is None else dcs(code)


def dialled(digits):
    """Strings of digits in [(block, digit)]: three or more, each within 1.5 s of the one before. Speech has now and then
    one that sounds like it, or two closer together than anyone sends them: 40 ms and a pause of 40 ms."""
    out, last = [], None
    for block, d in digits:
        if last is not None and block - last < 3:
            continue
        if last is None or block - last > 1.5 / BLOCK_S:
            out.append("")
        out[-1] += d
        last = block
    return [s for s in out if len(s) >= 3]


def fft(x):
    if len(x) == 1:
        return x
    a, b, n = fft(x[::2]), fft(x[1::2]), len(x)
    b = [v * cmath.exp(-2j * math.pi * k / n) for k, v in enumerate(b)]
    return [p + q for p, q in zip(a, b)] + [p - q for p, q in zip(a, b)]


EDGES = sorted({round(2 * 256 ** (i / 36)) for i in range(37)})         # of the bands below, in steps of 12.2 Hz: up to 6250 Hz


def spectrum(pcm):
    """What a transmitter sends without modulation, hum, noise and spurs of its own: (deviation in Hz, dB of 1 Hz deviation in each band of EDGES)
    in the quietest pieces of 82 ms, or (None, None) if it is too short. For a comparison by steady-state spectrum, as in Kennedy, Scanlon, Mullany, Buddhikot,
    Nolan and Rondeau, "Radio Transmitter Fingerprinting: A Steady State Frequency Domain Approach", 2008. That needs a bare carrier: speech covers it."""
    each = []
    for p in pcm:
        m = sum(p) / len(p)
        each.append((m, sum(v * v for v in p) / len(p) - m * m))
    runs = sorted((sum(v for _, v in each[i:i + 4]), i) for i in range(0, len(pcm) - 3, 4))[:8]
    if len(runs) < 4:
        return None, None
    power = [0.0] * 512
    for _, i in runs:
        x = [v for p in pcm[i:i + 4] for v in p][:1024]
        m = sum(x) / 1024
        for k, v in enumerate(fft([(v - m) * HZ * (1 - math.cos(2 * math.pi * (j + 0.5) / 1024)) for j, v in enumerate(x)])[:512]):
            power[k] += abs(v) ** 2 / (1024 * 1024 * 0.75 * len(runs))          # their sum: the mean square
    return round((sum(v for v, _ in runs) / 4 / len(runs)) ** 0.5 * HZ), [round(10 * math.log10(sum(power[a:b]) + 1e-3), 1) for a, b in zip(EDGES, EDGES[1:])]


def fingerprint(blocks, off):
    """Of the raw audio of one transmission, [(signal there, 320 samples)]: hz, how far its carrier is off the channel; rms, its
    deviation; start, the frequency in the first 150 ms from hz, every 5 ms: how its oscillator settles; quiet and spectrum, see spectrum().
    off: Hz to take away, the dongle's error. None if it is shorter than half a second."""
    pcm = [p for sig, p in blocks if sig]
    if len(pcm) < 20:
        return None
    body = pcm[6:-2]                                    # settled, and before the noise at the end
    n = sum(map(len, body))
    mean = sum(map(sum, body)) / n
    rms = max(0, sum(v * v for p in body for v in p) / n - mean * mean) ** 0.5
    start = [v for p in pcm[:6] for v in p]
    quiet, bands = spectrum(body)
    return {"quiet": quiet, "spectrum": bands, "hz": round(mean * HZ - off), "rms": round(rms * HZ), "start": [round((sum(start[i:i + 64]) / 64 - mean) * HZ) for i in range(0, len(start) - 63, 64)]}


KEY_RATE, KEY_STEP, KEY_FROM, KEY_TO = 25000, 10, -15, 75       # samples a second; samples in a step, 0.4 ms; steps kept around the moment of half amplitude


def keyup(parts):
    """How a transmitter comes on, from the I and Q around that moment (src/keyup.c), [(block, part, shift, bytes)]: rise, ms from 10 to 90% of the amplitude; snr, dB;
    level, dB of its later level every 0.4 ms from 6 ms before half of the amplitude to 30 ms after; freq, Hz from its later frequency at the same times,
    None while it is weaker than -12 dB. None if the start is not in it or it is too weak: under 12 dB over the noise."""
    parts = sorted(parts)
    if len(parts) < 4 or [p[1] for p in parts] != list(range(len(parts))) or parts[-1][0] - parts[0][0] != len(parts) - 1:
        return None
    z = []
    for _, _, shift, b in parts:
        v = [(x - 256 if x > 127 else x) << shift for x in b]
        z += [complex(i, q) for i, q in zip(v[::2], v[1::2])]
    p = [abs(v) ** 2 for v in z]
    total = [0.0]
    for v in p:
        total.append(total[-1] + v)
    mean = lambda a, b: (total[b] - total[a]) / (b - a)
    later = sorted(mean(k, k + KEY_STEP) for k in range(1920, len(p) - KEY_STEP, KEY_STEP))
    full, noise = later[len(later) // 2], min(mean(k, k + 100) for k in range(0, 541, 20))
    if full < 16 * noise or not full:
        return None
    smooth = [mean(k - 4, k + 5) for k in range(4, len(p) - 4)]         # 0.36 ms; from sample 4
    at = next((k for k in range(len(smooth) - 50) if smooth[k] > full / 4 and mean(k + 4, k + 54) > full / 4), None)
    if at is None or at + 4 + KEY_FROM * KEY_STEP < 0 or at + 4 + KEY_TO * KEY_STEP + 6 > len(p):
        return None
    lo, hi = at, at
    while lo > 0 and smooth[lo] > max(0.01 * full, 2 * noise):
        lo -= 1
    while hi < len(smooth) - 1 and smooth[hi] < 0.81 * full:
        hi += 1
    turn = [b * a.conjugate() for a, b in zip(z, z[1:])]
    end = sum(turn[1920:], 0j)
    level, freq = [], []
    for s in range(KEY_FROM, KEY_TO):
        k = at + 4 + s * KEY_STEP
        v = max(mean(k - 5, k + 5) - noise, 1e-9)
        level.append(max(-30, round(10 * math.log10(v / full), 1)))
        t = sum(turn[k - 5:k + 5], 0j) * end.conjugate()
        freq.append(round(cmath.phase(t) * KEY_RATE / 2 / math.pi) if v > full / 16 and v > 4 * noise and t else None)
    return {"rise": round((hi - lo) / KEY_RATE * 1000, 2), "snr": round(10 * math.log10(full / noise)) if noise else 99, "level": level, "freq": freq}
