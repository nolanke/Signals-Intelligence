"""Tests for the Ethernet service. Called by build.py net-test (PC build of the
DSP code, fed with Ethernet frames made here) and net-board (the real board).
The down-converter is checked against a separate Python model."""
import array, cmath, functools, math, operator, os, random, struct, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import build as B, dsplink as L

MAC, PC = bytes.fromhex("0024ba7a85e0"), bytes.fromhex("020000000001")
IP, PCIP = bytes([192, 168, 2, 100]), bytes([192, 168, 2, 101])


def csum(b):
    b += b"\0" * (len(b) & 1)
    s = sum(struct.unpack(">%dH" % (len(b) // 2), b))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return s ^ 0xFFFF


def ipv4(proto, body, dst=IP, frag=0, mac=MAC):
    h = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(body), 7, frag, 64, proto, 0, PCIP, dst)
    h = h[:10] + struct.pack(">H", csum(h)) + h[12:]
    return mac + PC + b"\x08\x00" + h + body


def udp(data, port=6472):
    h = struct.pack(">HHHH", 50000, port, 8 + len(data), 0)
    s = csum(PCIP + IP + struct.pack(">HH", 17, 8 + len(data)) + h + data) or 0xFFFF
    return ipv4(17, h[:6] + struct.pack(">H", s) + data)


class HostLink:
    """The PC build of the DSP code. Can lose 1 packet in n, both ways."""
    def __init__(self, exe, lose=0):
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.q, self.lose, self.rnd = [], lose, random.Random(3)

    def raw(self, f):
        self.p.stdin.write(struct.pack("<I", len(f)) + f)
        self.p.stdin.flush()
        return self.p.stdout.read(struct.unpack("<I", self.p.stdout.read(4))[0])

    def _lost(self):
        return self.lose and self.rnd.random() * self.lose < 1

    def send(self, b):
        if self._lost():
            return
        r = self.raw(udp(b))
        if r and not self._lost():
            assert r[:14] == PC + MAC + b"\x08\x00" and csum(r[14:34]) == 0, "bad reply header"
            n = struct.unpack(">H", r[38:40])[0]
            assert csum(r[26:34] + struct.pack(">HH", 17, n) + r[34:34 + n]) == 0, "bad UDP checksum"
            assert r[34:38] == struct.pack(">HH", 6472, 50000), "bad ports"
            self.q.append(r[42:34 + n])

    def recv(self, timeout):
        return self.q.pop(0) if self.q else None

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def protocols(h):
    arp = lambda ip: b"\xff" * 6 + PC + bytes.fromhex("08060001080006040001") + PC + PCIP + bytes(6) + ip + bytes(18)
    assert h.raw(arp(IP)) == PC + MAC + bytes.fromhex("08060001080006040002") + MAC + IP + PC + PCIP, "ARP"
    assert h.raw(arp(PCIP)) == b"", "ARP for another address"
    for n in (0, 1, 32, 1472):
        e = struct.pack(">BBHHH", 8, 0, 0, 1, n) + bytes(i & 255 for i in range(n))
        e = e[:2] + struct.pack(">H", csum(e)) + e[4:]
        r = h.raw(ipv4(1, e))
        assert r[34] == 0 and csum(r[34:]) == 0 and csum(r[14:34]) == 0 and r[38:] == e[4:], "ping %d" % n
    ok = udp(struct.pack("<4I", L.MAGIC, 0, 0, 0))
    assert len(h.raw(ok)) == 42 + 56, "HELLO"
    flip = lambda i: ok[:i] + bytes([ok[i] ^ 1]) + ok[i + 1:]
    bad = {"IP checksum": flip(22), "UDP checksum": flip(50), "short": ok[:30], "cut": ok[:-1],
           "fragment": ipv4(17, ok[34:], frag=0x2000), "other address": ipv4(17, ok[34:], dst=PCIP),
           "broadcast": ipv4(17, ok[34:], mac=b"\xff" * 6), "other port": udp(ok[42:], 6473),
           "no magic": udp(bytes(16)), "tiny": udp(b"x"), "bad header length": ok[:14] + b"\x4f" + ok[15:]}
    for k, f in bad.items():
        assert h.raw(f) == b"", "answered a bad packet: " + k
    rnd = random.Random(1)
    for _ in range(3000):                           # damaged packets must not crash it
        f = bytearray(ok)
        for _ in range(rnd.randint(1, 4)):
            f[rnd.randrange(12, len(f))] = rnd.randrange(256)
        h.raw(bytes(f[:rnd.randint(1, len(f))]))
    print("ARP, ping, UDP and %d kinds of bad packet: OK" % len(bad))


def packet_bits(frame):
    """AX.25 bits with flags, FCS and bit stuffing."""
    crc = 0xFFFF
    for c in frame:
        crc ^= c
        for _ in range(8):
            crc = crc >> 1 ^ (0x8408 if crc & 1 else 0)
    bits, ones = [0, 1, 1, 1, 1, 1, 1, 0] * 20, 0
    for c in frame + struct.pack("<H", crc ^ 0xFFFF):
        for i in range(8):
            b = c >> i & 1
            bits.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                bits.append(0)
                ones = 0
    bits += [0, 1, 1, 1, 1, 1, 1, 0] * 3
    return bits


def packet_audio(info, weak=1.0):
    """A packet as audio at 12.5 kS/s, the 2200 Hz tone `weak` times the other,
    and its frame."""
    adr = lambda c, last: bytes(ord(x) << 1 for x in c.ljust(6)) + bytes([0x60 | last])
    frame = adr("APRS", 0) + adr("N0CALL", 1) + b"\x03\xf0" + info
    out, tone, ph, last = [], 1200, 0.0, -1
    bits = packet_bits(frame)
    for k in range(int(len(bits) * 12500 / 1200.0)):
        i = k * 1200 // 12500
        if i != last:
            last = i
            if not bits[i]:
                tone = 3400 - tone
        ph += 2 * math.pi * tone / 12500
        out.append(math.sin(ph) * (weak if tone == 2200 else 1.0))
    return out, frame


def packet_signal(info=b"!5300.00N/00700.00W-C6472 Ethernet test"):
    """One APRS packet as RTL-SDR bytes, with noise and a stronger signal
    150 kHz away. Returns (frame, bytes)."""
    adr = lambda c, last: bytes(ord(x) << 1 for x in c.ljust(6)) + bytes([0x60 | last])
    frame = adr("APRS", 0) + adr("N0CALL", 1) + b"\x03\xf0" + info
    bits = packet_bits(frame)
    out, tone, ta, ph, pi = bytearray(), 1200, 0.0, 0.0, 2 * math.pi
    rnd = random.Random(2)
    noise = [rnd.gauss(0, 6) for _ in range(9973)]
    n = int(len(bits) * L.RATE / 1200.0) // 704 * 704
    last = -1
    for k in range(n):
        i = k * 1200 // L.RATE
        if i != last:
            last = i
            if not bits[i]:
                tone = 3400 - tone
        ta += pi * tone / L.RATE
        ph += pi * (L.OFFSET + 3000 * math.sin(ta)) / L.RATE
        z = pi * ((L.OFFSET + 150000) * k % L.RATE) / L.RATE
        out.append(int(127.5 + 20 * math.cos(ph) + 70 * math.cos(z) + noise[k % 9973]))
        out.append(int(127.5 + 20 * math.sin(ph) + 70 * math.sin(z) + noise[(k * 7 + 5) % 9973]))
    return frame, bytes(out)


def ddc_model(u):
    """Hash of the down-converter output, from complex arithmetic."""
    h = B.ddc_taps()
    x = [0j] * (len(h) - 32)
    rot = (1, -1j, -1, 1j)
    x += [complex(2 * u[2 * k] - 255, 2 * u[2 * k + 1] - 255) * rot[k % 4] for k in range(len(u) // 2)]
    d = 2166136261
    for k in range(0, len(u) // 2, 32):
        s = sum(a * b for a, b in zip(x[k:k + len(h)], h))
        i, q = (int(s.real) + 256) >> 9, (int(s.imag) + 256) >> 9
        d = ((d ^ (i & 0xFFFF | (q & 0xFFFF) << 16)) * 16777619) & 0xFFFFFFFF
    return d


def service(link):
    """Recording and synthetic RTL-SDR signal through the whole path."""
    ok, st = L.replay(link)
    ok &= (st.h_audio, st.h_soft) == (0x7A16E8AA, 0x60AD530A)      # USB run, 2026-12-24
    print("Recording:", "OK" if ok else "FAILED")
    frame, u = packet_signal()
    got = []
    c = L.Client(link, lambda f, at: got.append(f))
    c.start(1)
    for i in range(0, len(u), L.CHUNK):
        c.data(u[i:i + L.CHUNK])
    st = c.finish()
    good = got == [frame] and st.samples == len(u) // 64
    same = st.h_iq == ddc_model(u)
    print("Synthetic RTL-SDR packet: %s; down-converter %s the Python model"
          % ("OK" if good else "FAILED %s" % got, "matches" if same else "DOES NOT MATCH"))
    return ok and good and same


def speech():
    """2.2 s of the Windows voice at 12.5 kS/s, -1..1. None if there is no voice."""
    import wave
    p = os.path.join(ROOT, "build", "speech.wav")
    if not os.path.exists(p):
        cmd = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
               "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(12500, 'Sixteen', 'Mono');"
               "$s.SetOutputToWaveFile('%s', $f); $s.Speak('Echo India seven, this is a test call, listening on channel forty.'); $s.Dispose()" % p)
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=True, timeout=40)
        except (OSError, subprocess.SubprocessError):
            return None
    with wave.open(p) as w:
        assert w.getframerate() == 12500
        x = struct.unpack("<%dh" % w.getnframes(), w.readframes(w.getnframes()))
    first = next(i for i, v in enumerate(x) if abs(v) > 1500)
    x = x[first:first + 27500]
    pre = [b - 0.86 * a for a, b in zip(x, x[1:])]              # FM pre-emphasis
    top = max(map(abs, pre))
    return [v / top for v in pre]


def keyed(text="EI2CYR", wpm=20, tone=800):
    """CW identification at 12.5 kS/s, -1..1."""
    dot, out, ph = int(12500 * 1.2 / wpm), [], 0.0
    env = []
    for c in text:
        for e in B.MORSE[c]:
            env += [1] * (dot if e == "." else 3 * dot) + [0] * dot
        env += [0] * 2 * dot
    for e in env:
        ph += 2 * math.pi * tone / 12500
        out.append(e * math.sin(ph))
    return out


def fm_channels(signals, seconds):
    """RTL-SDR bytes at 2.4 MS/s holding signals (MHz, amplitude, audio at
    12.5 kS/s or None for a plain carrier), with noise. Complex audio is sent
    as it is: a one-sided spectrum makes SSB."""
    import radiolog as R
    n = int(seconds * R.RATE) // 672 * 672
    rnd, size = random.Random(4), 4096
    cs = [math.cos(2 * math.pi * i / size) for i in range(size)]
    # Pieces from anywhere in it: noise that repeats is a row of lines, a voice to core 4.
    noise = [127.5 + rnd.gauss(0, 5) for _ in range(60000)]
    i_, q_ = [], []
    while len(i_) < n:
        for a in (i_, q_):
            k = rnd.randrange(59000)
            a += noise[k:k + 1000]
    del i_[n:], q_[n:]
    for mhz, amp, audio in signals:
        ph, base = rnd.random() * size, (mhz - R.CENTRE) * 1e6 / R.RATE * size
        dev = 2500.0 / R.RATE * size
        if audio and isinstance(audio[0], complex):
            for k in range(min(n, (len(audio) - 1) * 192)):
                ph += base
                j, f = k // 192, (k % 192) / 192.0
                z = amp * (audio[j] + (audio[j + 1] - audio[j]) * f)
                a = int(ph) & 4095
                i_[k] += z.real * cs[a] - z.imag * cs[a - 1024]
                q_[k] += z.real * cs[a - 1024] + z.imag * cs[a]
            continue
        for k in range(n):
            j = k // 192                                        # 2.4 MS/s / 12.5 kS/s
            ph += base + (dev * audio[j] if audio and j < len(audio) else 0)
            a = int(ph) & 4095
            i_[k] += amp * cs[a]
            q_[k] += amp * cs[a - 1024]
    out = bytearray(2 * n)
    out[0::2] = bytes(max(0, min(255, int(v))) for v in i_)
    out[1::2] = bytes(max(0, min(255, int(v))) for v in q_)
    return bytes(out)


def sideband(x):
    """Real audio at 12.5 kS/s to its positive frequencies (Hilbert filter)."""
    h = [(2 / (math.pi * k) * (0.54 + 0.46 * math.cos(math.pi * k / 64))) if k % 2 else 0.0 for k in range(-63, 64)]
    p = [0.0] * 63 + list(x) + [0.0] * 63
    return [complex(x[i], sum(p[i + 126 - j] * h[j] for j in range(0, 127, 2))) for i in range(len(x))]


def ident():
    """CW identification with a distorted tone, as EI2SBR sends it (600 Hz, third
    harmonic 8 dB down), and one with hiss over its tone, as EI2CYR comes in
    (1000 Hz, 60 to 80% of the sound): dropped alone, cut out when speech follows."""
    import array, radiolog as R
    rnd = random.Random(5)
    a, b = keyed("EI2SBR", 20, 600), keyed("EI2SBR", 20, 1800)
    cw = [5000 * (p + 0.4 * q) + rnd.gauss(0, 100) for p, q in zip(a, b)]
    def run(x):
        n = R.AUDIO
        return R.clean([(1, array.array("h", [int(v) for v in x[i:i + n]])) for i in range(0, len(x) - n + 1, n)])
    pcm, why = run(cw)
    ok = pcm is None and why == "cw"
    noise = [rnd.gauss(0, 1100) for _ in range(len(cw) * 2)]
    hiss = [p - q for p, q in zip(noise, noise[1:])]        # rises with frequency, as after an FM detector
    weak = [3600 * p + q for p, q in zip(keyed("EI2CYR", 20, 1000), hiss)]
    pcm, why = run(weak)
    ok = ok and pcm is None and why == "cw"
    v = speech()
    if v:
        v = [6000 * s for s in v]
        alone, _ = run(v)
        for x in (cw, weak):
            both, _ = run(x + [rnd.gauss(0, 100) for _ in range(12500)] + v)
            ok = ok and alone is not None and both is not None and abs(len(both) - len(alone)) < 0.4 * R.FS
    print("CW identification with a distorted or noisy tone left out: %s" % ("OK" if ok else "WRONG"))
    return ok


def active():
    """The list of active frequencies: carriers, SSB, clicks, overload, restart."""
    import tempfile, radiolog as R
    rnd, t0 = random.Random(6), 1.8e9
    with tempfile.TemporaryDirectory() as d:
        a, count = R.Activity(d), [65530] * 192             # the counter wraps
        a.old = list(count)
        for k in range(200):                                # 45 s
            t, band = k * 0.2253, []
            for b in range(192):
                p, n = 134 * rnd.uniform(0.85, 1.15), 0
                if b == 13 and (5 < t < 10 or 20 < t < 25):         # FM on V17, twice
                    p, n = 50000, 8
                if b == 192 - 60 and 12 < t < 18 and k % 4:         # SSB on 144.300
                    p = 3000
                if b == 40 and k == 60:                             # a click
                    p, n = 50000, 1
                if k == 150:                                        # overload
                    p *= 1000
                count[b] = (count[b] + n) & 65535
                band.append((int(p), int(p) if n else 0, count[b]))
            a.add(band, t0 + t)
        a.save(t0 + 60)
        e = {x["mhz"]: x for x in R.Activity(d).entries()}
        ok = sorted(e) == [144.3, 145.2125] and e[145.2125]["times"] == 2 and e[145.2125]["channel"] == "V17"
        ok = ok and 9 < e[145.2125]["seconds"] < 11 and e[144.3]["times"] == 1 and 3 < e[144.3]["seconds"] < 6.5
        a.save(t0 + 11 * 86400)
        ok = ok and a.entries() == []
    print("List of active frequencies: %s" % ("OK" if ok else "WRONG %s" % e))
    return ok


def ft8_slot(name, kind="ft8", hz=1000):
    """A 12 kS/s recording from tests/ft8 as the FT8 channel gives it: I/Q at
    25 kS/s, audio of 1000 Hz (hz) at 0. The mirror image that a real signal leaves is
    outside what ft8.c lets through."""
    import wave
    with wave.open(os.path.join(ROOT, "tests", kind, name + ".wav")) as w:
        assert w.getparams()[:3] == (1, 2, 12000)
        x = array.array("h", w.readframes(w.getnframes()))
    size = max(max(x), -min(x)) / 8000.0
    x = [0] * 16 + [v / size for v in x] + [0] * 16
    fir = []                                            # 25 / 12 more samples, 32 taps
    for p in range(25):
        t = [k - 15 - p * 12 % 25 / 25.0 for k in range(32)]
        fir.append([(math.sin(math.pi * v) / (math.pi * v) if v else 1.0) * (0.54 + 0.46 * math.cos(math.pi * v / 16.5)) for v in t])
    turn = [(math.cos(2 * math.pi * k * hz / 25000), -math.sin(2 * math.pi * k * hz / 25000)) for k in range(50)]
    out = array.array("h", bytes(4 * 376320))           # 588 blocks: 15 s and a little
    for n in range(min(376320, (len(x) - 32) * 25 // 12)):
        k = n * 12 // 25
        v = sum(map(operator.mul, x[k + 1:k + 33], fir[n % 25]))
        c, s = turn[n % 50]
        out[2 * n], out[2 * n + 1] = int(v * c), int(v * s)
    return out


def ft8_known(messages):
    """Tones of known strength in noise: for the signal strength and the times.
    messages: (tones, audio Hz, seconds late, dB in 2500 Hz)."""
    rnd, sigma = random.Random(8), 60.0                 # of I and of Q, over 25 kHz
    noise = [rnd.gauss(0, sigma) for _ in range(99991)]
    n = 376320
    z = [complex(noise[k % 99991], noise[(3 * k + 7) % 99991]) for k in range(n)]
    for tones, hz, late, db in messages:
        amp, ph = math.sqrt(2 * sigma * sigma / 10 * 10 ** (db / 10.0)), 0.3
        k = int((0.5 + late) * 25000)
        for t in tones:
            w = 2 * math.pi * (hz - 1000 + 6.25 * int(t)) / 25000
            for i in range(4000):
                z[k + i] += amp * cmath.exp(1j * (ph + w * i))
            ph, k = ph + 4000 * w, k + 4000
    out = array.array("h")
    for v in z:
        out.append(int(v.real)), out.append(int(v.imag))
    return out


# Made with ft8_lib's encoder; that they decode like real messages is checked with
# the recordings. text, (from, to, locator), tones, audio Hz, seconds late, dB.
FT8_KNOWN = [
    ("CQ EI2ABC IO63", ("EI2ABC", "CQ", "IO63"), "3140652000000001047377445507676427713140652634605414505602755053054123653140652", 700, 0.0, 0),
    ("EI2ABC GW4XYZ -12", ("GW4XYZ", "EI2ABC", ""), "3140652226277233077243200117461422463140652315357162550117706736741051773140652", 1503.1, 0.6, -10),
    ("CQ DX EI5XYZ/P IO53", ("EI5XYZ/P", "CQ DX", "IO53"), "3140652000001047547233513057672364503140652435515463342122107771575726233140652", 2300, -0.3, -16),
    ("EI2ABC DL4XYZ JO31", ("DL4XYZ", "EI2ABC", "JO31"), "3140652226277233045322721710547424643140652415423566220763016215111601653140652", 2704, 0.2, -19)]


def inject(r, z, core, each=None):
    """Send I/Q at 25 kS/s to core 2, 3, 4 or 5 in place of its channel, to core 3 in place of MSK144 (6), or to
    core 5 in place of WSPR (7)."""
    d = z.tobytes()
    for h in range(len(d) // 2560 * 2):
        for _ in range(4000):
            r.link.send(r._msg(11, h | {2: 0, 3: 1 << 31, 4: 1 << 30, 5: 3 << 30, 6: 1 << 29, 7: 7 << 29}[core], r.session, d[1280 * h:1280 * h + 1280]))
            end = time.monotonic() + 0.02
            while r._take(r.link.recv(0.02)) != 0x8B and time.monotonic() < end:
                pass
            if r.half_next == h + 1:
                break
        else:
            raise SystemExit("Core %d does not take the samples." % core)
        if each and h % 40 == 0:
            each()


def keying(text, wpm, start):
    """(on, off) times in seconds of Morse, 5 ms edges left out."""
    dot, t, out = 1.2 / wpm, start, []
    for word in text.split(" "):
        for ch in word:
            for e in B.MORSE[ch]:
                n = (3 if e == "-" else 1) * dot
                out.append((t, t + n))
                t += n + dot
            t += 2 * dot
        t += 4 * dot
    return out


# text, WPM, Hz from 144.050, start in seconds, dB in 500 Hz, wrong characters allowed
CW_KNOWN = [("CQ CQ DE EI2ABC EI2ABC K", 22, 310, 1.5, 15, 0),
            ("EI2ABC DE G4XYZ = UR RST 599 5NN QTH LONDON QTH LONDON NAME JOHN JOHN HW CPY? EI2ABC DE G4XYZ KN", 28, 335, 19.0, 20, 0),
            ("VVV DE GB3VHF IO91", 14, -1240, 4.0, 9, 1)]


def cw_channel():
    """The CW step at 25 kS/s: the texts above in noise, a carrier, and a voice."""
    rnd, sigma, n = random.Random(11), 60.0, 66 * 25000
    noise = [rnd.gauss(0, sigma) for _ in range(99991)]
    x, y = [noise[k % 99991] for k in range(n)], [noise[(3 * k + 7) % 99991] for k in range(n)]

    def add(on, off, hz, db):
        amp, w = sigma * math.sqrt(2 * 500 / 25e3 * 10 ** (db / 10.0)), 2 * math.pi * hz / 25e3
        a, b = int(on * 25000), min(n, int(off * 25000))
        for k in range(a, b):
            g = amp * min(1.0, (k - a + 1) / 125.0, (b - k) / 125.0)
            x[k] += g * math.cos(w * k)
            y[k] += g * math.sin(w * k)
    for text, wpm, hz, at, db, _ in CW_KNOWN:
        for on, off in keying(text, wpm, at):
            add(on, off, hz, db)
    add(10.0, 30.0, 1500, 20)                           # a carrier
    v = speech()
    if v:                                               # SSB voice at 45 s
        z = sideband(v)
        for k in range(min(n - 45 * 25000, 2 * len(z) - 2)):
            c = 6 * 60.0 * z[k // 2]
            x[45 * 25000 + k] += c.real
            y[45 * 25000 + k] += c.imag
    out = array.array("h", bytes(4 * n))
    out[0::2] = array.array("h", [int(max(-32000, min(32000, a))) for a in x])
    out[1::2] = array.array("h", [int(max(-32000, min(32000, a))) for a in y])
    return out


def cw(link):
    """CW on core 3: known texts come out once each, nothing else is taken for CW."""
    import radiolog as R
    z = _mon.setdefault("cwrx", cw_channel() if "cwrx" not in _mon else None)
    r, got = R.Radio(link), []
    r.open()
    r.ask(10, 0, r.session)
    before, t0 = dict(r.core3), len(z) / 50000.0
    inject(r, z, 3, lambda: got.extend(r.cw()))
    time.sleep(0.3)
    got += r.cw()
    good = [m for m in got if R.is_morse(m)]
    ok = len(good) == len(CW_KNOWN) and r.core3["lost"] == before["lost"] and r.core3["carriers"] > before["carriers"]
    for text, wpm, hz, at, db, most in CW_KNOWN:
        m = [m for m in good if abs(m["hz"] - hz) <= 8 and abs(m["block"] * 0.0256 - at) < 0.6]
        wrong = B.edits(text, m[0]["text"]) if m else len(text)
        fine = len(m) == 1 and wrong <= most and abs(m[0]["wpm"] - wpm) <= 2 and abs(m[0]["snr"] - db) <= 3
        ok &= fine
        print("CW %+d Hz, %d WPM, %d dB: %s: %s" % (hz, wpm, db, m or "not found", "OK" if fine else "WRONG"))
    print("  from a carrier, voice and noise: %s; %d carriers left alone: %s"
          % ([m["text"] for m in got if m not in good], r.core3["carriers"] - before["carriers"], "OK" if ok else "WRONG"))
    busy = r.core3["busy"] - before["busy"]
    if busy:
        print("Core 3 busy: %.1f%%" % (busy * 1024 / (t0 * 6.25e6)))
    return ok


# Parity bits of the LDPC(128,90) code, from WSJT-X (ldpc_128_90_generator.f90, GPL v3): bit k is in row r's sum
MSK_PARITY = (
              "a08ea80879050a5e94da994 59f3b48040ca089c81ee880 e4070262802e31b7b17d3dc 95cbcbaf032dc3d960bacc8 "
              "c4d79b5dcc21161a254ffbc 93fde9cdbf2622a70868424 e73b888bb1b01167379ba28 45a0d0a0f39a7ad2439949c "
              "759acef19444bcad79c4964 71eb4dddf4f5ed9e2ea17e0 80f0ad76fb247d6b4ca8d38 184fff3aa1b82dc66640104 "
              "ca4e320bb382ed14cbb1094 52514447b90e25b9e459e28 dd10c1666e071956bd0df38 99c332a0b792a2da8ef1ba8 "
              "7bd9f688e7ed402e231aaac 00fcad76eb647d6a0ca8c38 6ac8d0499c43b02eed78d70 2c2c764baf795b4788db010 "
              "0e907bf9e280d2624823dd0 b857a6e315afd8c1c925e64 8deb58e22d73a141cae3778 22d3cb80d92d6ac132dfe08 "
              "754763877b28c187746855c 1d1bb7cf6953732e04ebca4 2c65e0ea4466ab9f5e1deec 6dc530ca37fc916d1f84870 "
              "49bccbbee152355be7ac984 e8387f3f4367cf45a150448 8ce25e03d67d51091c81884 b798012ffa40a93852752c8 "
              "2e43307933adfca37adc3c8 ca06e0a42ca1ec782d6c06c c02b762927556a7039e638c 4a3e9b7d08b6807f8619fac "
              "45e8030f68997bb68544424 7e79362c16773efc6482e30 "
).split()


def msk_tones(to, who, grid):
    """The 144 tones of a standard MSK144 message, from its description in WSJT-X (genmsk_128_90.f90) and
    in "The FT4 and FT8 Communication Protocols", QEX July 2020. Not made with our own code or ft8_lib."""
    def call(c):
        if c == "CQ":
            return 2
        al = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        c, n = (c if c[2].isdigit() else " " + c).ljust(6), 0
        for v, size, first in zip(c, (37, 36, 10, 27, 27, 27), (0, 1, 1, 10, 10, 10)):
            n = n * size + (0 if first == 10 and v == " " else al.index(v) - first)
        return 2063592 + 4194304 + n
    g = ((ord(grid[0]) - 65) * 18 + ord(grid[1]) - 65) * 100 + int(grid[2:])
    m = "{:028b}0{:028b}00{:015b}001".format(call(to), call(who), g)
    crc = int(m, 2) << 19
    for k in range(95, 12, -1):
        if crc >> k & 1:
            crc ^= 0x35D7 << (k - 13)
    m += "{:013b}".format(crc)
    m += "".join(str(bin(int(p, 16) >> 2 & int(m, 2)).count("1") & 1) for p in MSK_PARITY) if len(m) == 90 else ""
    s = [2 * int(c) - 1 for c in "01110010" + m[:48] + "01110010" + m[48:]]
    out = []
    for i in range(72):
        out += [1 - (s[2 * i + 1] * s[2 * i] + 1) // 2, 1 + (s[2 * i + 1] * s[(2 * i + 2) % 144] - 1) // 2]
    return out


# message, Hz from 144.3615, seconds: start and length, dB in 2500 Hz
MSK_KNOWN = [(("CQ", "EI0TST", "IO53"), 120, 1.0, 0.16, 8), (("EI0TST", "GW4XYZ", "IO81"), -90, 3.1, 0.3, 3), (("CQ", "DL1ABC", "JN58"), 30, 5.0, 1.2, 0)]


def msk_channel():
    """The MSK144 step at 25 kS/s: three pings in noise."""
    rnd, sigma, n = random.Random(12), 60.0, 8 * 25000
    noise = [rnd.gauss(0, sigma) for _ in range(99991)]
    out = array.array("h")
    for k in range(n):
        out.append(int(noise[k % 99991])), out.append(int(noise[(3 * k + 7) % 99991]))
    for (to, who, grid), hz, at, sec, db in MSK_KNOWN:
        amp, ph, t = sigma * math.sqrt(2 * 2500 / 25e3 * 10 ** (db / 10.0)), 0.7, msk_tones(to, who, grid)
        for k in range(int(sec * 25000)):
            ph += 2 * math.pi * (hz - 1000 + (500 if t[k * 2 // 25 % 144] else -500)) / 25000
            i = 2 * (int(at * 25000) + k)
            out[i] += int(amp * math.cos(ph))
            out[i + 1] += int(amp * math.sin(ph))
    return out


def msk(link):
    """MSK144 on core 3: pings recorded off the air (samples of WSJT-X, 2018-12-11), and
    messages of known strength. Each comes out once, and nothing else."""
    import radiolog as R
    if "msk" not in _mon:
        _mon["msk"] = ft8_slot("pings", "msk144", 2500)[:4 * 640 * 164], msk_channel()
    r, ok = R.Radio(link), True
    r.open()
    for z, want in zip(_mon["msk"], (["K1JT WA4CQG EM72", "CQ W4IMD EM84", "CQ KD9VV EN71"], [" ".join(k[0]) for k in MSK_KNOWN])):
        got, was = [], (dict(r.core3), dict(r.core3b), dict(r.core3c))
        r.ask(10, 0, r.session)
        inject(r, z, 6, lambda: got.extend(r.msk()))
        time.sleep(1)
        got += r.msk()
        r.cw(), r.tones()
        good = [m["text"] for m in got] == want and r.core3c["lost"] == was[2]["lost"] and r.core3["lost"] == was[0]["lost"] and r.core3b["lost"] == was[1]["lost"]
        if want[0].startswith("CQ"):
            first = got[0]["block"] - (1.0 + 0.08) / 0.0256 if got else 0
            good &= len(got) == 3 and all(abs(m["hz"] - hz) <= 6 and abs(m["snr"] - db) <= 4 and (m["to"], m["from"], m["grid"]) == who
                                          and at - 0.05 < (m["block"] - first) * 0.0256 < at + sec + 0.1 for m, (who, hz, at, sec, db) in zip(got, MSK_KNOWN))
        busy = r.core3c["busy"] - was[2]["busy"]
        print("MSK144: %s%s: %s" % ("; ".join("%s (%+d Hz, %d dB, %d put right)" % (m["text"], m["hz"], m["snr"], m["fixed"]) for m in got) or "nothing",
                                    ", core 3 busy %.1f%%" % (busy * 1024 / (len(z) / 50000.0 * 6.25e6)) if busy else "", "OK" if good else "WRONG"))
        ok &= good
    return ok


# message, Hz from 144.4905, seconds late, dB in 2500 Hz, Hz a minute
WSPR_KNOWN = [("EI0TST IO53 37", -41.3, 0.4, -15, 0), ("PJ4/K1ABC 33", 12.6, -0.5, -20, 1), ("<PJ4/K1ABC> FK52UD 33", 60.2, 1.1, -26, 0)]
WSPR_HASH = {"PJ4/K1ABC": 19735, "EI0TST/P": 28191, "GM4XYZ/12": 32684}       # worked out with nhash.c of WSJT-X


def wspr_bits(text):
    """The 50 bits of a message, from the description in the WSPR 2.0 User's Guide and G4JNT's
    'The WSPR Coding Process': independent of tools/wspr.py, but for the hash, WSPR_HASH."""
    a, w = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ ", text.split()
    call, dbm, extra = w[0], int(w[-1]), None
    if call[0] == "<":                                  # its locator, turned by one, in place of the callsign
        extra, call, dbm = WSPR_HASH[call[1:-1]], w[1][1:] + w[1][0], -dbm - 1
    elif len(w) == 2:
        p, s = call.split("/")
        if len(s) > 2:                                  # something in front
            call, n = s, 0
            for c in p.rjust(3):
                n = 37 * n + a.index(c)
        else:
            call, n = p, 60000 + (a.index(s) if len(s) == 1 else int(s) + 26)
        extra, dbm = n % 32768, dbm + 1 + n // 32768
    if not call[2].isdigit():
        call = " " + call
    v = [a.index(c) for c in call.ljust(6)]
    n = (v[0] * 36 + v[1]) * 10 + v[2]
    for x in v[3:]:
        n = n * 27 + x - 10
    if extra is None:
        g = w[1]
        extra = (179 - 10 * (ord(g[0]) - 65) - int(g[2])) * 180 + 10 * (ord(g[1]) - 65) + int(g[3])
    return n << 22 | extra * 128 + dbm + 64


def wspr_tones(text):
    """The 162 tones of a message, from the same description."""
    sync = "110000001000111000100101111000000010010100000010110011010001101000011010101010010010110001101010001000001001001110110011010001110000010100110000000110101100011000"
    reg, out, s, n = 0, [], [0] * 162, wspr_bits(text)
    for i in range(81):
        reg = (reg << 1 | (n >> 49 - i & 1 if i < 50 else 0)) & 0xFFFFFFFF
        out += [bin(reg & 0xF2D05351).count("1") & 1, bin(reg & 0xE4613C47).count("1") & 1]
    out = iter(out)
    for i in range(256):
        j = int(format(i, "08b")[::-1], 2)
        if j < 162:
            s[j] = next(out)
    return [int(a) + 2 * b for a, b in zip(sync, s)]


def wspr_channel():
    """The step at 144.4875 MHz at 25 kS/s from the start of a period: the messages above in noise."""
    rnd, sigma, n = random.Random(13), 60.0, 640 * 4500
    noise = [int(rnd.gauss(0, sigma)) for _ in range(199999)]
    out = array.array("h", (noise * (2 * n // len(noise) + 1))[:2 * n])
    out[1::2] = array.array("h", (noise[777:] + noise[:777])[::-1] * (n // len(noise) + 1))[:n]
    for text, hz, late, db, drift in WSPR_KNOWN:
        amp, ph, tones = sigma * math.sqrt(2 * 2500 / 25e3 * 10 ** (db / 10.0)), 0, wspr_tones(text)
        wave = [round(amp * math.cos(2 * math.pi * k / 4096)) for k in range(4096)]
        at = int((1 + late) * 25000)
        for k in range(0, 162 * 8192 * 25 // 12 - 63, 64):      # turns / 2^32 in one sample
            step = round((3000 + hz + (tones[k * 12 // 25 // 8192] - 1.5) * 12000 / 8192 + drift * (k / 25000 - 55.3) / 60) * 2 ** 32 / 25000)
            i = 2 * (at + k)
            turn = [p >> 20 & 4095 for p in range(ph, ph + 64 * step, step)]
            out[i:i + 128:2] = array.array("h", map(operator.add, out[i:i + 128:2], [wave[p] for p in turn]))
            out[i + 1:i + 128:2] = array.array("h", map(operator.add, out[i + 1:i + 128:2], [wave[p - 1024] for p in turn]))
            ph += 64 * step
    return out


def wspr(link):
    """WSPR on core 5: three messages of known strength come out once each, and nothing else."""
    import radiolog as R, wspr as S
    if "wspr" not in _mon:
        _mon["wspr"] = wspr_channel()
    r, z, got = R.Radio(link), _mon["wspr"], []
    r.open()
    was, was5 = dict(r.core5b), dict(r.core5)
    r.ask(10, 0, r.session)
    inject(r, z, 7, lambda: got.extend(r.wspr()))
    end, t = time.monotonic() + 100, time.monotonic()
    while r.core5b["periods"] == was["periods"] and time.monotonic() < end:
        time.sleep(0.2)
        got += r.wspr()
    t = time.monotonic() - t
    got += r.wspr()
    r.qpsk()
    want = [(wspr_bits(k[0]),) + k[1:] for k in WSPR_KNOWN]
    first = got[0]["block"] if got else 0
    ok = sorted(m["bits"] for m in got) == sorted(w[0] for w in want) and r.core5b["lost"] == was["lost"] and r.core5["lost"] == was5["lost"]
    for m in got:
        for bits, hz, late, db, drift in want:
            if m["bits"] == bits:
                ok &= abs(m["hz"] - hz) < 0.8 and abs(m["dt"] - late) < 0.1 and abs(m["snr"] - db) <= 2 and abs(m["drift"] - drift) <= 1 and m["block"] == first
    busy = r.core5b["busy"] - was["busy"]
    print("WSPR: %s%s: %s" % ("; ".join("%s (%+.1f Hz, %d dB, %+.1f s, %+.1f Hz/min)" % (S.unpack(m["bits"], WSPR_HASH), m["hz"], m["snr"], m["dt"], m["drift"]) for m in got) or "nothing",
                              ", core 5 busy %.1f%% of 2 minutes, %.1f s after the last sample" % (busy * 1024 / 750e6, t) if busy else "", "OK" if ok else "WRONG"))
    return ok


def wspr_text():
    """What WSPR messages say, for all three kinds, and what no station can have sent."""
    import tempfile, radiolog as R, wspr as S
    ok = all(S.hashed(c) == h for c, h in WSPR_HASH.items())
    for t, want in (("EI0TST IO53 37", ("EI0TST", "IO53", 37)), ("K1ABC FN42 0", ("K1ABC", "FN42", 0)), ("G4AAA RR99 60", ("G4AAA", "RR99", 60)), ("PJ4/K1ABC 33", ("PJ4/K1ABC", "", 33)),
                    ("F/G4AAA 60", ("F/G4AAA", "", 60)), ("9Z/G4AAA 27", ("9Z/G4AAA", "", 27)), ("ZZZ/G4AAA 27", ("ZZZ/G4AAA", "", 27)), ("EI0TST/P 20", ("EI0TST/P", "", 20)), ("GM4XYZ/12 13", ("GM4XYZ/12", "", 13)),
                    ("<EI0TST/P> IO53AB 23", ("EI0TST/P", "IO53ab", 23))):
        ok &= S.unpack(wspr_bits(t), ["K1ABC", "EI0TST/P"]) == want
    v = wspr_bits("EI0TST IO53 37")
    ok &= S.unpack(wspr_bits("<EI0TST/P> IO53AB 23")) == ("", "IO53ab", 23)
    ok &= [S.unpack(x) for x in (0, (1 << 50) - 1, v | 0x3FFF80, 262177560 << 22 | v & 0x3FFFFF)] == [None] * 4
    with tempfile.TemporaryDirectory() as d:            # the callsign, then only its hash
        lg, heard = R.Log(d), {"block": 0, "hz": 1.5, "drift": 0.0, "snr": -20, "dt": 0.1}
        now = time.time() // 120 * 120
        for i, t in enumerate(("<PJ4/K1ABC> FK52UD 33", "PJ4/K1ABC 33", "<PJ4/K1ABC> FK52UD 33")):
            lg.wspr.add(dict(heard, bits=wspr_bits(t)), now - 600 + 120 * i + 0.3)
        lg.wspr.add(dict(heard, bits=0), now)
        e = R.Log(d).wspr.newest(9)
        ok &= [x["from"] for x in e] == ["PJ4/K1ABC", "PJ4/K1ABC", ""] and e[0]["grid"] == "FK52ud" and e[0]["time"] == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 360))
        lg.finish()
    print("What WSPR messages say: %s" % ("OK" if ok else "WRONG"))
    return ok


def wspr_net():
    """What goes to WSPRnet, against a server of our own on this PC. Nothing is sent to the real one."""
    import http.server, tempfile, threading, urllib.parse, wsprnet as N
    got, answers = [], ["busy", None, "1 spot(s) added", "1 spot(s) added"]

    class Server(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode(), keep_blank_values=True)))
            a = answers[min(len(got), len(answers)) - 1]
            self.send_response(200 if a else 503)
            self.end_headers()
            self.wfile.write((a or "").encode())

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as d:
        ok = N.station(d) is None
        for text, on in (('{"callsign": "n1dq", "locator": "FN42hn", "pskreporter": true}', False), ('{"callsign": "n1dq", "locator": "FN42hn", "wsprnet": true}', True), ('{"callsign": "x", "locator": "FN42hn", "wsprnet": true}', False)):
            with open(os.path.join(d, "station.json"), "w") as f:
                f.write(text)
            ok &= bool(N.station(d)) == on
    off, n, at = N.Reporter(None), N.Reporter({"callsign": "N1DQ", "locator": "FN42hn"}, "http://127.0.0.1:%d/post/" % s.server_port, 0, 0.1), time.time() // 120 * 120
    ok &= not off.add("EI0TST", "IO53", 37, 144490512.4, -21, 0.1, 0.2, at) and off.state() is None
    ok &= not n.add("N1DQ", "FN42", 37, 144490512.4, -21, 0.1, 0.2, at) and not n.add("", "IO53ab", 37, 144490512.4, -21, 0.1, 0.2, at)
    n.add("GW4XYZ", "IO81", 30, 144490500.0, -25, -0.4, -1.2, at)           # not taken, and not sent again
    for _ in range(100):
        if n.error:
            break
        time.sleep(0.05)
    ok &= "busy" in (n.error or "") and n.sent == 0
    n.add("EI0TST", "IO53", 37, 144490512.4, -21, 0.1, 0.2, at)             # the server fails once: sent again
    n.add("PJ4/K1ABC", "", 33, 144490441.0, -9, 0.0, 0.0, at)
    for _ in range(100):
        if n.sent == 2:
            break
        time.sleep(0.05)
    t = time.gmtime(at)
    want = {"function": "wspr", "date": time.strftime("%y%m%d", t), "time": time.strftime("%H%M", t), "sig": "-21", "dt": "0.1", "drift": "0", "tqrg": "144.490512", "tcall": "EI0TST", "tgrid": "IO53",
            "dbm": "37", "version": N.VERSION, "rcall": "N1DQ", "rgrid": "FN42hn", "rqrg": "144.489000", "mode": "2"}
    ok &= [g["tcall"] for g in got] == ["GW4XYZ", "EI0TST", "EI0TST", "PJ4/K1ABC"] and got[2] == want and got[0]["drift"] == "-1" and got[3]["tgrid"] == ""
    ok &= n.sent == 2 and n.error is None and not n.wait
    s.shutdown()
    print("Reports for WSPRnet: %s" % ("OK" if ok else "WRONG: %s" % got))
    return ok


def openings():
    """2 m is open when far stations or a strong beacon say so, not for one meteor or a wrong decode; one notice each time."""
    import tempfile, mentions as M, opening as O, radiolog as R
    now, sent = time.time() // 60 * 60, []
    at = lambda ago: time.strftime(O.FORM, time.localtime(now - ago))
    one = lambda call, grid, ago: {"time": at(ago), "from": call, "grid": grid}
    f = R.Ft8Log.__new__(R.Ft8Log)
    f.reporter = R.P.Reporter({"callsign": "EI0TST", "locator": "IO63AA"}, lambda d: None)
    usual = [{"time": at(120 * k), "db": -4.0 + k % 3, "heard": k % 10 != 9} for k in range(720, 30, -1)]
    beacon = lambda db: usual + [{"time": at(120 * k), "db": db, "heard": True} for k in range(29, 0, -1)]
    why = lambda ft8=(), wspr=(), b=(): O.reasons(ft8, wspr, b, f.km, now)
    ok = 200 < f.km("IO92") < O.FAR < f.km("JO22") < 900 and f.km("") is None
    ok &= why([one("F1ABC", "JO22", 900)]) == [] and len(why([one("F1ABC", "JO22", 900), one("F1ABC", "JO22", 60)])) == 1         # a meteor; the real thing
    ok &= len(why([one("F1ABC", "JO22", 900), one("PA0AAA", "JO21", 60)])) == 2 and len(why((), [one("F1ABC", "JO22", 900)])) == 1
    ok &= why([one("F1ABC", "JO22", 4000), one("F1ABC", "JO22", 60)]) == [] and why([one("G1ABC", "IO92", 90)] * 3) == [] and why([one("VK1AA", "QF44", 90)] * 3) == []
    ok &= why((), (), beacon(-1.0)) == [] and why((), (), beacon(9.0)) == ["the beacon GB3NGI is 12 dB stronger than usual"] and why((), (), beacon(9.0)[-60:]) == []
    with tempfile.TemporaryDirectory() as d:
        mail = M.Mail(d, lambda to, password, m: sent.append(m))
        data = {"ft8": []}
        o = O.Openings(R.OpeningLog(d), lambda: (data["ft8"], [], [], f.km), mail.note)
        ok &= o.look(now) == []
        data["ft8"] = [one("F1ABC", "JO22", 60), one("F1ABC", "JO22", 30)]
        for k in range(30):                             # an hour: one notice
            o.look(now + 60 * k)
        ok &= len(o.state()["entries"]) == 1 and o.state()["now"] == ["F1ABC, JO22, %d km, in FT8" % f.km("JO22")]
        O.Openings(R.OpeningLog(d), lambda: (data["ft8"], [], [], f.km), mail.note).look(now + 120)        # after a restart
        ok &= len(M._read(mail.box, [])) == 1 and mail.state()["waiting"] == 0
        M._write(mail.conf, {"to": "a@example.com", "password": M.protect("x")})
        mail.step(now + 60)
        ok &= len(sent) == 1 and sent[0]["Subject"] == "2 m is open" and "F1ABC" in sent[0].get_content() and M._read(mail.box, []) == []
        mail.note("late", "")
        mail.step(time.time() + M.SOON + 1)
        ok &= len(sent) == 1
    print("Openings of 2 m: %s" % ("OK" if ok else "WRONG"))
    return ok


SSB_KNOWN = ((-1000, 20), (640, 12), (0, 12), (1000, 8), (-370, 6))      # Hz off the channel, dB in 2.4 kHz


def ssb_channel():
    """The SSB step at 25 kS/s: the Windows voice from stations off frequency, in
    noise. Returns samples, when each began (s), the voice at 12.5 kS/s."""
    import wave
    with wave.open(os.path.join(ROOT, "build", "speech.wav")) as w:
        v = struct.unpack("<%dh" % w.getnframes(), w.readframes(w.getnframes()))
    v = v[:max(i for i, a in enumerate(v) if abs(a) > 300)]                 # it ends with silence
    v = sideband([b - 0.7 * a for a, b in zip(v, v[1:])])
    rms = math.sqrt(sum(abs(c) ** 2 for c in v) / len(v))
    rnd, sigma, every = random.Random(12), 60.0, 2 * len(v) + 50000
    noise = [rnd.gauss(0, sigma) for _ in range(99991)]
    n, starts = 25000 + len(SSB_KNOWN) * every + 6 * 25000, []
    x, y = [noise[k % 99991] for k in range(n)], [noise[(3 * k + 7) % 99991] for k in range(n)]
    for i, (hz, db) in enumerate(SSB_KNOWN):
        at, amp = 25000 + i * every, sigma * math.sqrt(2 * 2400 / 25e3 * 10 ** (db / 10.0)) / rms
        starts.append(at / 25e3)
        turn, w = cmath.exp(2j * math.pi * hz / 25e3), complex(amp)
        for k in range(2 * len(v) - 2):
            c = (v[k // 2] + v[(k + 1) // 2]) * 0.5 * w
            w *= turn
            x[at + k] += c.real
            y[at + k] += c.imag
    out = array.array("h", bytes(4 * n))
    out[0::2] = array.array("h", [int(max(-32000, min(32000, a))) for a in x])
    out[1::2] = array.array("h", [int(max(-32000, min(32000, a))) for a in y])
    return out, starts, v


def ssb(link):
    """SSB on core 4: stations off frequency are tuned in, and the audio is their voice."""
    import radiolog as R
    if speech() is None:
        print("No Windows voice: the SSB tuning is NOT tested")
        return True
    if "ssb" not in _mon:
        _mon["ssb"] = ssb_channel()
    z, starts, v = _mon["ssb"]
    r, got = R.Radio(link), []
    r.open()
    r.ssb()
    before = dict(r.core4)

    def fetch():
        r.ask(0, 0, 0)
        got.extend(r.fetch_audio())
    inject(r, z, 4, fetch)
    fetch()
    r.ssb()
    blocks = len(z) // 1280
    ok = [g[2] for g in got] == list(range(blocks - R.SSB_LATE)) and r.core4["lost"] == before["lost"] and not r.core4["late"]
    print("SSB: %d blocks, %d lost, %d late: %s" % (len(got), r.core4["lost"] - before["lost"], r.core4["late"], "OK" if ok else "WRONG"))
    for (hz, db), at in zip(SSB_KNOWN, starts):
        a, b = int((at + 0.3) / 0.0256), int((at + len(v) / 12500.0) / 0.0256)
        t = [R.tuning(g[1]) for g in got[a:b]]
        right = sum(abs(q[1] - hz) <= 30 for q in t) / float(len(t))
        # The audio against the voice, 40 ms at a time: the phase turns with the rest of the error.
        x = [s * 2.0 ** R.tuning(g[1])[0] for g in got[a:b] for s in g[4]]
        o, like, all_ = int(round(a * 320 - at * 12500)), 0.0, 0.0
        for lag in range(-140, 1, 2):
            s = [(abs(sum(p * q.conjugate() for p, q in zip(x[k:k + 500], v[k + o + lag:k + o + lag + 500]))),
                  math.sqrt(sum(p * p for p in x[k:k + 500]) * sum(abs(q) ** 2 for q in v[k + o + lag:k + o + lag + 500]) / 2)) for k in range(2000, len(x) - 1000, 9000)]
            like = max(like, sum(p for p, _ in s) / sum(q for _, q in s))
        fine = right > 0.9 and like > (0.75 if db > 10 else 0.6)
        ok &= fine
        print("SSB %+d Hz, %d dB: tuned to %+d Hz, right %.0f%% of the time, %s, %.2f like the voice: %s"
              % (hz, db, max(set(q[1] for q in t), key=[q[1] for q in t].count), 100 * right, "sure" if sum(q[2] for q in t) > len(t) / 2 else "not sure", like, "OK" if fine else "WRONG"))
    same = _mon.setdefault("ssbhash", r.status.h_audio) == r.status.h_audio
    print("SSB audio hash %08x%s" % (r.status.h_audio, "" if same else ": DIFFERS from the first run"))
    busy = r.core4["busy"] - before["busy"]
    if busy:
        print("Core 4 busy: %.1f%%" % (busy * 1024 / (blocks * 0.0256 * 6.25e6)))
    return ok and same


QPSK_CASES = ((0, 0, 0, 25), (1, 80, 1500, 12), (0, -80, -1500, 9))     # raised high notes, clock ppm, Hz off, dB in 25 kHz


def qpsk_channel():
    """The step of 144.950 MHz at 25 kS/s: packets of il2p_model.py as the NinoTNC's 3600 QPSK, in noise.
    Returns samples and the frames in order."""
    import il2p_model as M
    rnd = random.Random(21)
    data = bytes(rnd.randrange(256) for _ in range(700))
    frames = [a for a, _ in M.EXAMPLES] + [M.EXAMPLES[2][0] + data, bytes.fromhex("868240404040e0868240404040616868404040406303f0") + b"by way of a repeater"]
    coded = [M.encode(f) for f in frames]
    spoilt = M.EXAMPLES[2][0] + b"wrong check sum"
    frames, coded = frames + [spoilt], coded + [M.encode(spoilt)[:-2] + bytes(v ^ 0x7F for v in M.encode(spoilt)[-2:])]
    roll, x, want = 0.35, [], []

    def pulse(t):                                       # root raised cosine
        if abs(t) < 1e-6:
            return 1 + roll * (4 / math.pi - 1)
        if abs(abs(4 * roll * t) - 1) < 1e-6:
            a = math.pi / 4 / roll
            return roll / math.sqrt(2) * ((1 + 2 / math.pi) * math.sin(a) + (1 - 2 / math.pi) * math.cos(a))
        return ((math.sin(math.pi * t * (1 - roll)) + 4 * roll * t * math.cos(math.pi * t * (1 + roll)))
                / (math.pi * t * (1 - (4 * roll * t) ** 2)))
    shape = [pulse(i / 256.0) for i in range(256 * 6)]
    for tilt, ppm, off, db in QPSK_CASES:
        bits, turn, s = [0] * 120, 0, []
        for f in coded:
            bits += [v >> k & 1 for v in M.SYNC.to_bytes(3, "big") + f for k in range(7, -1, -1)]
        for i in range(0, len(bits), 2):
            turn += {3: 0, 2: 1, 1: 3, 0: 2}[bits[i] * 2 + bits[i + 1]]
            s.append(1j ** (turn % 4))
        every, a = 25000 / 1800 / (1 + ppm * 1e-6), []
        for i in range(int((len(s) + 10) * every)):
            u = i / every - 5
            v = sum(s[k] * shape[int(abs(u - k) * 256)] for k in range(max(0, math.ceil(u - 5)), min(len(s), int(u + 5) + 1)))
            a.append((v * cmath.exp(2j * math.pi * 1650 * i / 25000)).real)
        if tilt:
            a = [q - p for p, q in zip([0.0] + a, a)]
        top, phase, sigma = max(map(abs, a)), 0.0, 4000 / math.sqrt(2) * 10 ** (-db / 20.0)
        for v in [None] * 6000 + a + [None] * 3000:
            c = 0
            if v is not None:
                phase += 2 * math.pi * (2500 * v / top + off) / 25000
                c = 4000 * cmath.exp(1j * phase)
            x += [int(c.real + rnd.gauss(0, sigma)), int(c.imag + rnd.gauss(0, sigma))] if c else [int(rnd.gauss(0, sigma)), int(rnd.gauss(0, sigma))]
        want += frames
    x += [0] * (-len(x) % 1280)
    return array.array("h", x), want


def qpsk(link):
    """3600 bit/s packet on core 5: every frame of the model comes out once, and nothing else."""
    import il2p_model as M, radiolog as R
    ok = all(M.encode(a) == b and M.decode(b) == a for a, b in M.EXAMPLES)
    print("IL2P model against the examples of the specification: %s" % ("OK" if ok else "WRONG"))
    if "qpsk" not in _mon:
        _mon["qpsk"] = qpsk_channel()
    (z, want), r, got = _mon["qpsk"], R.Radio(link), []
    r.open()
    before = dict(r.core5)
    inject(r, z, 5, lambda: got.extend(r.qpsk()))
    time.sleep(0.2)
    got += r.qpsk()
    lost = r.core5["lost"] - before["lost"]
    fine = [g[0] for g in got] == want and all(g[4] != g[0].endswith(b"wrong check sum") for g in got) and not lost
    print("3600 bit/s packets: %d of %d, %d bytes repaired, %d not sent, %d blocks lost: %s" % (
        sum(g[0] in want for g in got), len(want), sum(g[3] for g in got), sum(g[0] not in want for g in got), lost, "OK" if fine else "WRONG"))
    busy = r.core5["busy"] - before["busy"]
    if busy:
        print("Core 5 busy: %.1f%%" % (busy * 1024 / (len(z) / 50000.0 * 6.25e6)))
    return ok and fine


def packet_map():
    """Reports for the packet map: the examples of its description, from frames. Nothing is sent."""
    import json, packetmap as P

    def ax(dest, src, cr, tail):
        name = lambda c, bits: "".join(chr(ord(v) << 1) for v in c.partition("-")[0].ljust(6)).encode("latin1") + bytes([bits | int(c.partition("-")[2] or 0) << 1])
        return name(dest, 0xE0 if cr == "C" else 0x60) + name(src, 0x61 if cr == "C" else 0xE1) + bytes(tail)
    ip = lambda c: ax(c, c, "C", b"")[:6] + bytes([int(c.partition("-")[2] or 0) << 1])
    get = lambda f: P.trace(f)[0]
    ok = get(ax("ID", "G8PZT-1", "C", [3, 240] + [65] * 24)) == {"srce": "G8PZT-1", "dest": "ID", "ctrl": 3, "l2Type": "UI", "modulo": 8, "cr": "C", "ilen": 24, "pid": 240, "ptcl": "DATA"}
    ok &= get(ax("G8PZT-14", "G8PZT-1", "C", [63])) == {"srce": "G8PZT-1", "dest": "G8PZT-14", "ctrl": 63, "l2Type": "C", "modulo": 8, "cr": "C", "pf": "P"}
    ok &= get(ax("G8PZT-1", "G8PZT-14", "R", [115])) == {"srce": "G8PZT-14", "dest": "G8PZT-1", "ctrl": 115, "l2Type": "UA", "modulo": 8, "cr": "R", "pf": "F"}
    ok &= get(ax("KIDDER-1", "G8PZT-11", "C", [66, 240, 1, 2])) == {"srce": "G8PZT-11", "dest": "KIDDER-1", "ctrl": 66, "l2Type": "I", "modulo": 8, "rseq": 2, "tseq": 1, "cr": "C", "ilen": 2, "pid": 240, "ptcl": "DATA"}
    ok &= get(ax("G8PZT", "G8PZT-1", "R", [161])) == {"srce": "G8PZT-1", "dest": "G8PZT", "ctrl": 161, "l2Type": "RR", "modulo": 8, "rseq": 5, "cr": "R"}
    d = get(ax("G8PZT", "G8PZT-1", "C", [232, 207]) + ip("G8PZT-1") + ip("G8PZT") + bytes([25, 0, 4, 0, 0, 1, 4]) + ip("G8PZT-4") + ip("G8PZT-1") + b"\0")
    ok &= d == {"srce": "G8PZT-1", "dest": "G8PZT", "ctrl": 232, "l2Type": "I", "modulo": 8, "rseq": 7, "tseq": 4, "cr": "C", "ilen": 36, "pid": 207, "ptcl": "NET/ROM",
                "l3type": "NetRom", "l3src": "G8PZT-1", "l3dst": "G8PZT", "ttl": 25, "l4type": "CONN REQ", "fromCct": 4, "srcUser": "G8PZT-4", "srcNode": "G8PZT-1", "window": 4}
    ok &= P.trace(b"") is None and P.trace(bytes(range(40))) is None
    sent, fail = [], [OSError("no network")]

    def send(b):
        if fail:
            raise fail.pop()
        sent.append(json.loads(b))
        return len(sent[-1]), 0
    r = P.Reporter("EI0TST", send)
    now = int(time.time())
    took = [r.add(get(ax("ID", c, "C", [3, 240, 65])), 144.95, now) for c in ("G8PZT-1", "EI0TST-2")]
    r.flush()
    ok &= took == [True, False] and r.state()["waiting"] == 1 and bool(r.error)
    r.flush()
    ok &= sent == [[{"@type": "L2Trace", "reportFrom": "EI0TST", "time": now, "port": "144.950", "dirn": "rcvd", "isRF": True, "srce": "G8PZT-1", "dest": "ID",
                     "ctrl": 3, "modulo": 8, "cr": "C", "l2Type": "UI", "pid": 240, "ilen": 1, "ptcl": "DATA"}]] and r.state()["sent"] == 1 and not r.error
    ok &= not P.Reporter(None).add(d, 144.95, now)
    print("Reports for the packet map: %s" % ("OK" if ok else "WRONG"))
    return ok


def ft8(link):
    """FT8 periods recorded off the air, against what WSJT-X decoded from them, and
    messages of known strength. Sent to core 2 in place of its channel."""
    import radiolog as R
    if "ft8" not in _mon:
        _mon["ft8"] = [(n, ft8_slot(n)) for n in ("websdr_test1", "191111_110615")] + [
            ("known", ft8_known([k[2:] for k in FT8_KNOWN]))]
    r, ok = R.Radio(link), True
    r.open()
    for name, z in _mon["ft8"]:
        r.ask(10, 0, r.session)
        before = dict(r.core2)
        inject(r, z, 2)
        got, end = [], time.monotonic() + 14
        while r.core2["slots"] == before["slots"] and time.monotonic() < end:
            got += r.ft8()
        got += r.ft8()
        texts, sec = [m["text"] for m in got], r.core2["work"] * 1024 / 625e6
        good = r.core2["slots"] == before["slots"] + 1 and r.core2["lost"] == before["lost"] and len(set(texts)) == len(texts)
        if name == "known":
            got.sort(key=lambda m: m["hz"])
            for m, (text, who, _, hz, dt, db) in zip(got, FT8_KNOWN):
                good &= (abs(m["hz"] - hz) <= 3 and abs(m["dt"] - dt) <= 0.09 and abs(m["snr"] - db) <= 2
                         and m["text"] == text and (m["from"], m["to"], m["grid"]) == who)
            print("FT8 of known strength: %s" % ", ".join("%d Hz %+.2f s %d dB" % (m["hz"], m["dt"], m["snr"]) for m in got))
            good &= len(got) == len(FT8_KNOWN)
        else:
            with open(os.path.join(ROOT, "tests", "ft8", name + ".txt")) as f:
                want, at = {}, {}
                for line in f:                          # the country is after two spaces; faint copies of a strong one
                    t = line.split("~")[1].strip().split("  ")[0]
                    if int(line.split()[1]) > want.get(t, -99):
                        want[t], at[t] = int(line.split()[1]), int(line.split()[3])
            extra = [t for t in texts if t not in want]
            hit = [(m["snr"], want[m["text"]]) for m in got if m["text"] in want]
            strong = [t for t, db in want.items() if db >= -10 and t not in texts]
            # Under one 10 dB stronger, within 25 Hz: only readable once that is taken out, and then by luck
            # (5 of 7 starting points, 2026-12-25). Not required, so not counted either way.
            under = {t for t in want if any(want[o] >= want[t] + 10 and abs(at[o] - at[t]) <= 25 for o in want)}
            need = [t for t in want if t not in under]
            good &= not extra and sum(t in texts for t in need) >= 0.85 * len(need) and len(hit) >= 0.8 * len(want) and all(-6 <= a - b <= 13 for a, b in hit)
            print("FT8 recording %s: %d of WSJT-X's %d; not in its list: %s; missed above -10 dB: %s; under a stronger one: %s"
                  % (name, len(hit), len(want), extra, strong, sorted(under)))
            print("  strength minus WSJT-X's: %s" % " ".join("%+d" % (a - b) for a, b in hit))
        print("  %s%s" % ("OK" if good else "WRONG", "; decoded in %.1f s on core 2, of 15" % sec if sec else ""))
        ok &= good and sec < 12
    return ok


def waterfall():
    """The last 24 hours: from the recordings the first time, then from what is measured."""
    import json, tempfile, radiolog as R
    with tempfile.TemporaryDirectory() as d:
        now = time.time() // 600 * 600 + 300
        at = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
        with open(os.path.join(d, "log.jsonl"), "w") as f:      # 40 s, 10 of them in the next 10 minutes; 25 h old
            for t in (now - 330 - 3600, now - 90000):
                f.write(json.dumps({"time": at(t), "seconds": 40, "mhz": 145.5, "db": -40.0}) + "\n")
        a, i = R.Activity(d), R.bin_of(145.5) + R.Activity.EDGE
        w = a.waterfall(now)["rows"]
        ok = [(k, r) for k, r in enumerate(w) if r[1]] == [(6, [0, [[i, -40.0, 10.0]]]), (7, [0, [[i, -40.0, 30.0]]])]
        for k in range(12):                                     # 3 s of a steady signal on 144.300
            b = [(100, 0, 0)] * R.STEPS
            b[R.bin_of(144.3)] = (1 << 20, 1 << 20, 10 * (k + 1))
            a.add(b, now + k / 4.0)
        a.save(now + 60)
        w = R.Activity(d).waterfall(now)["rows"]
        got = [c for c in w[0][1] if c[0] == R.bin_of(144.3) + R.Activity.EDGE]
        ok &= len(w) == 144 and w[0][0] == 1 and len(got) == 1 and abs(got[0][1] - R.dbfs(1 << 20)) < 0.1 and 2 < got[0][2] < 4
        ok &= len(w[6][1]) == 1
    print("24-hour waterfall: %s" % ("OK" if ok else "WRONG"))
    return ok


def exported():
    """An export: what is in it, its check sums, and hostile text from the radio."""
    import csv, hashlib, io, json, tempfile, zipfile, export, radiolog as R
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "2026-12-24"))
        with open(os.path.join(d, "log.jsonl"), "w") as f:
            for t, c in (("10:00:00", "V17"), ("10:30:59", "S20"), ("11:00:00", "V17")):
                key = "2026-12-24_%s_%s" % (t.replace(":", ""), c)
                f.write(json.dumps({"id": key, "time": "2026-12-24 " + t, "channel": c, "mhz": 145.5, "place": "<x>", "seconds": 2, "db": -40.0,
                                    "file": "2026-12-24/%s.wav" % key, "wave": []}) + "\n")
                with open(os.path.join(d, "2026-12-24", key + ".wav"), "wb") as w:
                    w.write(key.encode() * 100)
        with open(os.path.join(d, "2026-12-24", "2026-12-24_100000_V17.json"), "w") as f:
            json.dump({"text": "=SUM(1) <script>", "words": [], "first": {"text": "before"}}, f)
        lg = R.Log(d)
        p = export.build(lg, "2026-12-24 10:00:00", "2026-12-24 10:30:59", "", "<b>Ref")
        try:
            with zipfile.ZipFile(p) as z:
                names, files = z.namelist(), {n: z.read(n) for n in z.namelist()}
        finally:
            os.remove(p)
        rows = list(csv.DictReader(io.StringIO(files["recordings.csv"].decode("utf-8-sig"))))
        sums = dict(reversed(l.split("  ")) for l in files["SHA256SUMS.txt"].decode().splitlines())
        page = files["report.html"].decode()
        ok = sum(n.startswith("audio/") for n in names) == 2 and set(sums) == set(names) - {"SHA256SUMS.txt"}
        ok &= all(hashlib.sha256(files[n]).hexdigest() == h for n, h in sums.items())
        ok &= [r["channel"] for r in rows] == ["V17", "S20"] and rows[0]["text"] == "'=SUM(1) <script>" and rows[0]["text_by_computer"] == "before"
        ok &= files[rows[0]["file"]] == b"2026-12-24_100000_V17" * 100 and rows[0]["sha256"] == sums[rows[0]["file"]]
        ok &= "<script>" not in page and "<b>Ref" not in page and "Corrected by a person" in page and "2026-12-24 10:00:00 UTC" in page
        ok &= len(export.choose(lg, "2026-12-24 10:00:00", "2026-12-24 12:00:00", "V17")) == 2
        lg.finish()
    print("Export: %s" % ("OK" if ok else "WRONG"))
    return ok


def aprs_is():
    """What goes to APRS-IS, against a server of our own on this PC. Nothing is sent to the real one."""
    import aprsis as A, radiolog as R, json, re, socket, tempfile, threading

    def frame(names, info, used=(), tail=b"\x03\xf0"):
        b = b""
        for i, c in enumerate(names):                       # to, from, via ...
            call, _, ssid = c.partition("-")
            b += bytes(ord(x) << 1 for x in call.ljust(6)) + bytes([0x60 | int(ssid or 0) << 1 | (0x80 if i in used else 0) | (i == len(names) - 1)])
        return b + tail + info
    me = "EI0TST-10"
    mice = b"`w5Il\x1c\x1f>/\x7f\xe9 "                     # Mic-E has bytes that are not text; all must stay
    good = [(frame(["APRS", "EI0AA-9"], b"!5300.00N/00700.00W-"), b"EI0AA-9>APRS,qAO,EI0TST-10:!5300.00N/00700.00W-"),
            (frame(["CQ", "DL0AA", "DP0SNX", "WIDE2-1"], b"=x\r\n", {2}), b"DL0AA>CQ,DP0SNX*,WIDE2-1,qAO,EI0TST-10:=x"),
            (frame(["S32U6T", "EI0BB", "EI0DG-1", "WIDE1", "WIDE2-1"], mice, {2, 3}), b"EI0BB>S32U6T,EI0DG-1,WIDE1*,WIDE2-1,qAO,EI0TST-10:" + mice)]
    bad = [frame(["APRS", "EI0AA", v], b"!x") for v in ("TCPIP", "TCPXX", "NOGATE", "RFONLY")] + [
        frame(["APRS", "EI0AA"], b"?APRS?"), frame(["APRS", "EI0AA"], b"}EI0BB>APRS,TCPIP,EI0AA*:!x"), frame(["APRS", "EI0AA"], b""),
        frame(["APRS", "EI0TST-3"], b"!x"), frame(["APRS", "EI0AA"], b"x", tail=b"\x03\xcf"), frame(["APRS", "EI0AA"], b"x" * 500), b"", b"\x03\xf0" * 9]
    ok = [A.line(f, me) for f, _ in good] == [w for _, w in good] and not any(A.line(f, me) for f in bad)
    ok &= A.place(53.50833, -7.25) == "5330.50NR00715.00W&" and A.place(-0.99999, 170.5) == "0100.00SR17030.00E&"
    with tempfile.TemporaryDirectory() as d, socket.create_server(("127.0.0.1", 0)) as srv:
        srv.settimeout(20)
        ok &= A.station(d) is None and not R.Packets(d).gate.add(good[0][0], time.time())       # no station.json: off
        with open(os.path.join(d, "station.json"), "w") as f:
            json.dump({"aprsis": {"callsign": me, "passcode": 12345, "lat": 53.50833, "lon": -7.25}}, f)
        g, got = A.Gate(A.station(d), srv.getsockname()), []

        def serve():
            c, _ = srv.accept()
            with c, c.makefile("rb") as r:
                c.sendall(b"# test 1.0\r\n")
                got.append(r.readline())
                time.sleep(0.5)
                c.sendall(b"# logresp EI0TST-10 verified, ser")   # in two parts, as TCP may
                time.sleep(0.2)
                c.sendall(b"ver T2TEST\r\n")
                got.extend(r.readline() for _ in range(3))
        t = threading.Thread(target=serve, daemon=True)
        g.add(good[0][0], time.time() - 100)                # too old: not sent
        for f in bad[:3] + [good[1][0], good[2][0]]:
            g.add(f, time.time())
        t.start()
        t.join(20)
        ok &= got == [b"user EI0TST-10 pass 12345 vers C6472-2m-monitor 1.0\r\n", b"EI0TST-10>APZ472,TCPIP*:!5330.50NR00715.00W&2 m receive-only gateway\r\n",
                      good[1][1] + b"\r\n", good[2][1] + b"\r\n"]
        time.sleep(0.1)
        ok &= g.sent == 2 and "12345" not in json.dumps(g.state())
        # A wrong passcode: said on the page, and no packet leaves.
        g, got = A.Gate(A.station(d), srv.getsockname()), []
        c, _ = srv.accept()
        g.add(good[0][0], time.time())
        with c:
            c.settimeout(5)
            c.sendall(b"# logresp EI0TST-10 unverified, server T2TEST\r\n")
            while True:
                b = c.recv(1000)
                if not b:
                    break
                got.append(b)
        time.sleep(0.2)
        ok &= b"".join(got).count(b"\n") == 1 and "passcode" in g.state()["error"] and not g.on
    print("Packets for APRS-IS, and what must not go there: %s" % ("OK" if ok else "WRONG"))
    return ok


def furthest():
    """The most distant FT8 station: km by another formula, from corners worked out by hand."""
    import threading, pskreporter as P, radiolog as R
    f = R.Ft8Log.__new__(R.Ft8Log)
    f.lock, f.reporter = threading.Lock(), P.Reporter({"callsign": "N1DQ", "locator": "FN42HN"}, lambda d: None)
    f.list = [{"from": c, "grid": g, "time": str(i)} for i, (c, g) in enumerate(
        (("EI2ABC", "IO63"), ("K1ABC", "FN31"), ("DL1ABC", "JN58"), ("G4AAA", ""), ("X1X", "ZZ99")))]
    a, o, b, p = (math.radians(v) for v in (42 + 13.5 / 24, -72 + 7.5 / 12, 48.5, 11.0))   # FN42HN, JN58
    km = 6371 * math.acos(math.sin(a) * math.sin(b) + math.cos(a) * math.cos(b) * math.cos(p - o))
    x = f.furthest()
    ok = x["call"] == "DL1ABC" and abs(x["km"] - km) <= 1 and x["time"] == "2"
    f.list = f.list[3:]
    ok &= f.furthest() is None
    f.reporter.station = None
    ok &= f.furthest() is None
    print("Furthest FT8 station: %s" % ("OK" if ok else "WRONG"))
    return ok


def psk():
    """Packets for PSK Reporter: against the example in its description, then taken
    apart again by the formats they carry. Nothing is sent."""
    import pskreporter as P
    ok = P.receiver("N1DQ", "FN42hn", "Homebrew v5.6") == bytes.fromhex(
        "99920020 044E314451 06464E3432686E 0D486F6D65627265772076352E36 0000")
    ok &= P.RECEIVER == bytes.fromhex("000300249992000300018002FFFF0000768F8004FFFF0000768F8008FFFF0000768F0000")
    out = []
    r = P.Reporter({"callsign": "N1DQ", "locator": "FN42HN"}, out.append)
    t = 1200960084
    took = [r.add(*a) for a in (("EI2ABC", "", 144175250, -10, t), ("EI2ABC", "IO63", 144175250, -8, t + 30), ("<EI2ABC>", "", 1, 0, t),
                                ("N1DQ", "", 1, 0, t), ("", "", 1, 0, t), ("CQ", "", 1, 0, t), ("GW4VXE/P", "IO71", 144175562, -4, t + 60),
                                ("PJ4/K1ABC", "RR73", 144175000, 3, t))]
    ok &= took == [True, False, False, False, False, False, True, True]
    r.flush()
    ok &= not r.add("EI2ABC", "IO63", 144175250, -10, t + 3000) and r.add("EI2ABC", "IO63", 144175250, -10, t + 3700)
    r.flush()
    d, got = out[0], []
    ok &= len(out) == 2 and struct.unpack(">HH", d[:4]) == (10, len(d)) and struct.unpack(">I", out[1][8:12]) == (3,)
    at, form = 16, {}
    while at < len(d):
        kind, n = struct.unpack(">HH", d[at:at + 4])
        b, at = d[at + 4:at + n], at + n
        ok &= n % 4 == 0
        if kind in (2, 3):
            ident, count = struct.unpack(">HH", b[:4])
            b, f = b[4 if kind == 2 else 6:], []
            for _ in range(count):
                i, size = struct.unpack(">HH", b[:4])
                f.append((i & 0x7FFF, size))
                b = b[8 if i & 0x8000 else 4:]
            form[ident] = f
        else:
            while len(b) > 3:
                e = {}
                for i, size in form[kind]:
                    if size == 0xFFFF:
                        size, b = b[0], b[1:]
                        e[i] = b[:size].decode()
                    else:
                        e[i] = int.from_bytes(b[:size], "big", signed=i == 6)
                    b = b[size:]
                got.append(e)
    ok &= got == [{2: "N1DQ", 4: "FN42HN", 8: P.SOFTWARE},
                  {1: "EI2ABC", 5: 144175250, 6: -10, 10: "FT8", 11: 1, 3: "IO63", 150: t},
                  {1: "GW4VXE/P", 5: 144175562, 6: -4, 10: "FT8", 11: 1, 3: "IO71", 150: t + 60},
                  {1: "PJ4/K1ABC", 5: 144175000, 6: 3, 10: "FT8", 11: 1, 3: "", 150: t}]
    print("PSK Reporter packets: %s" % ("OK" if ok else "WRONG: %s %s" % (took, got)))
    return ok


def slot_clock():
    """The start of a 15 s period is found although samples arrive in late bursts."""
    import radiolog as R
    c, rnd, t0, n = R.SlotClock(), random.Random(5), 1700000007.25, 0
    while n < 30 * R.RATE:
        n += 672 * 64
        t = t0 + n / R.RATE + rnd.random() * 0.05
        c.add(n, t)
    p = c.phase()
    want = (t0 % 120) * 25000
    ok = abs(p - want) < 250 and c.phase() is None
    print("Start of the periods of FT8 and WSPR: %.1f ms off: %s" % ((p - want) / 25, "OK" if ok else "WRONG"))
    return ok


def iss_passes():
    """The orbit against the sgp4 library 2.27, the passes over London (IO91WM)
    against skyfield: numbers made with those once. Nothing is downloaded."""
    import isspass as P, json, shutil, tempfile
    a = "1 25544U 98067A   26357.96178094  .00004904  00000+0  93929-4 0  9999"
    b = "2 25544  51.6328  80.8067 0006726 160.5949 199.5297 15.49970573601178"
    o, day = P.Orbit(a, b), 1798156800                      # 2026-12-25 00:00 UTC
    far = max(math.sqrt(sum((p - q) ** 2 for p, q in zip(o.at(o.epoch + h * 3600), r))) for h, r in (
        (0, (1086.4069, 6712.6509, -0.0003)), (24, (-1381.7521, -6640.0621, -357.7707)), (72, (-1970.6112, -6417.7628, -1031.9953))))
    want = [(1798162473.5, 1798163063.3, 18.6, "SW", "E"),
            (1798168221.4, 1798168872.3, 62.1, "SW", "E"), (1798174023.2, 1798174677.4, 86.0, "W", "E"),
            (1798179828.5, 1798180473.8, 52.1, "W", "SE"), (1798185643.5, 1798186203.4, 14.4, "W", "S")]
    d, calls = tempfile.mkdtemp(), []

    def get(text="ISS (ZARYA)\r\n%s\r\n%s\r\n" % (a, b)):
        calls.append(1)
        return text
    try:
        none = P.Passes(d, get)                             # no station.json: nothing is asked for
        ok = none.refresh(day) is None and not calls and none.state(day)["passes"] == [] and not none.state(day)["on"]
        with open(os.path.join(d, "station.json"), "w") as f:
            json.dump({"locator": "IO91WM"}, f)
        p = P.Passes(d, get)
        ok &= p.refresh(day) == P.EVERY and p.refresh(day + 9) == P.EVERY - 9 and len(calls) == 1
        got = p.state(day)["passes"]
        ok &= far < 0.001 and len(got) == 5 and all(
            abs(g["start"] - w[0]) < 2 and abs(g["end"] - w[1]) < 2 and abs(g["max"] - w[2]) < 1 and (g["from"], g["to"]) == w[3:]
            for g, w in zip(got, want))
        ok &= len(P.Passes(d, get).state(1798168300)["passes"]) >= 4    # kept on disk; one going on is included
        bad = P.Passes(d, lambda: get("<html>busy</html>"))
        ok &= bad.refresh(day + P.EVERY + 1) == P.RETRY and bool(bad.error) and len(bad.state(day)["passes"]) == 5
        ok &= bad.state(day + 20 * 86400)["passes"] == [] and bad.up(day + 20 * 86400) is None and none.up(day) is None     # too old an orbit
        ok &= all(abs(p.up(g["top"]) - g["max"]) <= 0.51 and abs(p.up(g["start"])) < 0.1 and p.up(g["start"] - 60) < 0 for g in got)
        ok &= not P.tle_ok(a[:-1] + "8", b)
        # SONATE-2, also against the two libraries; its orbit is not taken for the ISS, nor the other way round.
        a2 = "1 59112U 24043Q   26358.42278226  .00075032  00000+0  39163-3 0  9999"
        b2 = "2 59112  97.5588 163.3959 0003779 214.4474 145.6549 15.80665507157695"
        s = P.Passes(d, lambda: "SONATE-2\r\n%s\r\n%s\r\n" % (a2, b2), P.SONATE)
        ok &= s.refresh(day) == P.EVERY and P.Passes(d, get, P.SONATE).orbit.epoch == s.orbit.epoch and P.Passes(d, get).orbit.epoch == o.epoch
        ok &= P.Passes(d, get, P.SONATE).refresh(day + P.EVERY + 1) == P.RETRY
        far2 = max(math.sqrt(sum((p - q) ** 2 for p, q in zip(s.orbit.at(s.orbit.epoch + h * 3600), r))) for h, r in (
            (0, (-6432.0811, 1917.9881, 0.0018)), (24, (-2112.0983, -291.22, -6365.3805)), (72, (5286.0537, -696.5727, 4060.0927))))
        got2 = s.state(day)["passes"]
        want2 = [(1798167690.5, 1798168173.5, 14.5, "SE", "N"), (1798173072.2, 1798173606.3, 29.2, "S", "N"), (1798217993.8, 1798218537.7, 47.8, "N", "S")]
        fine = far2 < 0.001 and len(got2) == 3 and all(
            abs(g["start"] - w[0]) < 2 and abs(g["end"] - w[1]) < 2 and abs(g["max"] - w[2]) < 1 and (g["from"], g["to"]) == w[3:]
            for g, w in zip(got2, want2))
        print("SONATE-2: %.1f m from the reference: %s" % (far2 * 1000, "OK" if fine else "WRONG: %s" % got2))
        ok &= fine
    finally:
        shutil.rmtree(d)
    print("ISS: %.1f m from the reference, %d passes: %s" % (far * 1000, len(got), "OK" if ok else "WRONG: %s" % got))
    return ok


def lessons():
    """Learning from corrections: what was wrong twice in the same way is put right, with
    times; not what was seen once, put right in two ways, or right elsewhere."""
    import training as T
    a, b = "And the Tukov Kila Bravo, this is true.", "Echo India 0 Golf Kilo Bravo, listening through"
    one = [("the Tukov Kila Bravo here", "the Golf Kilo Bravo here")]
    two = one + [("morning Tukov Kila Bravo.", "morning Golf Kilo Bravo.")]
    rules = T.learn(two)
    ok = not T.learn(one) and rules == {("tukov", "kila"): "Golf Kilo"}
    ok &= T.learn(two + [("so Tukov Kila now", "so Gold Kilo now")]) == {} and T.learn(two + [("Tukov Kila", "Tukov Kila")]) == {}
    ok &= T.learn([("I hear it", "I heard it")] * 5) == {}          # too short: it is right too often
    got, n = T.apply([[0, 1, "This"], [1, 2, "Tukov"], [2, 3, "Kila,"], [3, 4, "hello"]], rules)
    v17 = T.learn([("T -I -2 -M -O -G.", "E-I-2-M-O-G."), ("TI2MOG", "EI2MOG"), ("T-I-2-M-O-G", "E-I-2-M-O-G"), ("TI2MOG", "I2MOG")])      # one slip of the user
    ok &= v17 == {("ti2mog",): "E-I-2-M-O-G"} and T.apply([[0, 1, "T"], [1, 2, "-I"], [2, 3, "-2"], [3, 4, "-M"], [4, 5, "-O"], [5, 6, "-G."], [6, 7, "Hi"]], v17) == ([[0, 6, "E-I-2-M-O-G."], [6, 7, "Hi"]], 1)
    ok &= n == 1 and got == [[0, 1, "This"], [1.0, 2.0, "Golf"], [2.0, 3.0, "Kilo,"], [3, 4, "hello"]]
    ok &= T.errors(b, b) == 0 and T.errors("one two three", "one too three four") == 2 and T.names([(a, b)]) == "Echo, India, Golf, Kilo"
    print("Learning from corrected texts: %s" % ("OK" if ok else "WRONG: %s %s" % (rules, got)))
    return ok


def edits():
    """A corrected text is kept, gives new callsigns, and can be taken back."""
    import collections, json, shutil, tempfile, threading, types
    import radiolog as R
    d = tempfile.mkdtemp()
    try:
        first = {"text": "Tukov Bravo", "words": [[0, 1, "Tukov"], [1, 2, "Bravo"]]}
        path = os.path.join(d, "x.json")
        with open(path, "w") as f:
            json.dump(first, f)
        t = R.Transcriber.__new__(R.Transcriber)
        t.lock, t.writing, t.done, t.watch, t.tries = threading.Lock(), threading.Lock(), {}, {}, collections.Counter()
        t.lessons = R.training.Lessons(d)
        with open(os.path.join(d, "x.wav"), "w") as f:
            f.write("sound")
        t.log = types.SimpleNamespace(lock=threading.Lock(), folder=d, entries=[{"id": "x_V17", "file": "x.wav"}, {"id": "y_V17", "file": "y.wav"}])
        ok = t.edit("x_V17", "Echo India 0 Golf Kilo Bravo") is None and [c[0] for c in t.get("x_V17")["calls"]] == ["EI0GKB"] and bool(t.get("x_V17")["edited"])
        t.done.clear()
        ok &= t._next()[0] == "y_V17" and t.get("x_V17")["text"] == "Echo India 0 Golf Kilo Bravo" and bool(t.get("x_V17")["edited"])      # after a restart
        copy = os.path.join(d, "training", "x_V17.")
        ok &= os.path.exists(copy + "wav") and R.training.Lessons(d).pairs == {"x_V17": ("Tukov Bravo", "Echo India 0 Golf Kilo Bravo")}
        ok &= t.edit("x_V17", "again") is None and t.edit("x_V17", None) is None and t.get("x_V17")["text"] == "Tukov Bravo" and "edited" not in t.get("x_V17")
        with open(path) as f:
            ok &= json.load(f) == first
        ok &= not os.path.exists(copy + "wav") and not t.lessons.pairs
        return ok and bool(t.edit("y_V17", "a")) and bool(t.edit("../x", "a"))
    finally:
        shutil.rmtree(d)


def irts():
    """Terms of the watch list are found in transcripts, and each is emailed once. No email is sent here."""
    import mentions as M, shutil, smtplib, tempfile
    say = lambda s: [[i, i + 1, w] for i, w in enumerate(s.split())]     # noqa: E731
    find = lambda s, *t: M.hits(say(s), {x: M.pattern(x) for x in t})    # noqa: E731
    ok = all(find(s, "IRTS").get("IRTS", []) == want for s, want in (
        ("a member of the IRTS, so", [4]), ("the I.R.T.S. news", [1]), ("I R T S news", [0, 1, 2, 3]), ("on the irts's site", [2]),
        ("the Irish Radio Transmitters Society", [1, 2, 3]), ("first parts of it", []), ("dirts and IRT stuff", []), ("I are tea's", []), ("", [])))
    ok &= all(bool(find(s, "EI5ABN")) == want for s, want in (           # not a real station's
        ("this is EI5ABN over", 1), ("E .I. 5 ABN/M", 1), ("Echo India 5, Alpha Bravo November, over", 1), ("echo indian five alfa bravo November", 1),
        ("Echo in 5th Alpha Bravo November", 1), ("India 5, Alpha Bravo November", 1), ("I5ABN", 0), ("EI4ABN", 0), ("Echo India 5, Alpha Bravo", 0), ("EI5ABNX", 0), ("November 5 Echo Delta", 0)))
    ok &= not find("EI0 in Dublin", "EI0IN") and find("Echo India 0 India November and IRTS", "EI0IN", "IRTS") == {"EI0IN": [0, 1, 2, 3, 4], "IRTS": [6]}
    ok &= find("the news  Bulletin today", "news bulletin") == {"news bulletin": [1, 2]}
    ok &= all([c[0] for c in M.callsigns(say(s))] == want.split() for s, want in (
        ("EI0ABC from GM0XYZ/M, over", "EI0ABC GM0XYZ"), ("this is Echo India 0, Alpha Bravo Charlie. Good", "EI0ABC"), ("K -5 -A -B -C, how", "K5ABC"),
        ("K -4Y -D -E, K -5 -A -S", "K4YDE K5AS"), ("85, AFS, K5, ABF, I'm", "K5ABF"), ("KC0, L -R -M", "KC0LRM"), ("Echo in 0 Alpha Bravo", "EI0AB"),
        ("EI4J, EI6J and B", ""), ("Echo India 0, Judy on mobile", ""), ("I got 5 of the MP3 files on 2M", ""), ("EI0ABC EI0ABC", "EI0ABC"), ("", "")))
    for s, want in (("I0A -BD", [["EI0ABC", 0, "I0A-BD", True]]), ("EI0ABC EI0ABD", [["EI0ABC", 0, "EI0ABC", True]]), ("EI0AXY", [["EI0AXY", 0, "EI0AXY", True]]), ("I0XYZ", [["I0XYZ", 0, "I0XYZ", True]])):
        ok &= M.callsigns(say(s), ["EI0ABC"]) == want
    ok &= M.callsigns(say("I0A -BD")) == [["I0ABD", 0, "I0A-BD", True]]
    ok &= all([(c[0], c[3]) for c in M.callsigns(say(s))] == want for s, want in (      # spelled, with words misheard
        ("Echo India zero, Juliet Golf Bravo", [("EI0JGB", True)]), ("Echo India 0, Juliet Gause Bravo.", [("EI0JGB", False)]),
        ("Echo Indian 0, Japan, America, over", [("EI0JA", False)]), ("Echo India 0, Japan and America, over", [("EI0JA", False)]), ("November 0, X -ray, Charlie X -ray. Go", [("N0XCX", True)]), ("X -ray, November 0, Alpha Bravo", [("N0AB", True)]),
        ("Golf might zero, uniform uniform bravo", [("GM0UUB", False)]), ("Echo India 0 Judith Oscar Echo and", [("EI0JOE", False)]),
        ("EI0AB Judy is here", [("EI0AB", True)]), ("Echo India 0, Alpha Bravo Judy", [("EI0AB", True)]), ("Echo India 0 Judy Akhil", []),
        ("Kilo Oscar for Alpha Indigo Yankee, listening.", [("KO4AIY", False)]), ("QO, Oscar 4, Alpha, indigo, mic", []), ("Oscar for the Mike", []),
        ("Japan and America in 5 days", []), ("I might zero in", []), ("Echo India 0 Juliet Gause Bravo. EI0JGB", [("EI0JGB", True)])))
    s = say("India 0, Golf Kilo Bravo, listening through.")
    ok &= [c[0::3] for c in M.callsigns(s, (), True)] == [["EI0GKB", False]] and [c[0] for c in M.callsigns(s)] == ["I0GKB"]
    ok &= [c[0::3] for c in M.callsigns(say("this is Lee K0E, the old Lee K0 Echo Echo LEMO, listening"))] == [["K0EEL", False]]
    ok &= [c[0::3] for c in M.callsigns(say("Echo India 0, Julia Gauss-Bravo."))] == [["EI0JGB", False]]
    old = [[0, 1, "And"], [1, 2, "the"], [2, 3, "Tukov"], [3, 4, "Bravo,"], [4, 5, "over"]]
    ok &= M.retime(old, "Echo India 0 Golf Bravo, over") == [[0, 0.75, "Echo"], [0.75, 1.5, "India"], [1.5, 2.25, "0"], [2.25, 3, "Golf"], [3, 4, "Bravo,"], [4, 5, "over"]]
    ok &= M.retime(old, "") == [] and M.retime([], "a b") == [[0, 0, "a"], [0, 0, "b"]] and M.retime(old, "And the Tukov Bravo over") == [w[:2] + [w[2].strip(",")] for w in old]
    ok &= edits()
    ok &= lessons()
    d, out, fail = tempfile.mkdtemp(), [], []

    def send(to, password, m):
        if fail:
            raise fail[0]
        out.append((to, password, m["Subject"], m.get_body().get_content(), [(a.get_filename(), a.get_content()) for a in m.iter_attachments()]))

    def load(path):                                         # the MP3 encoder is not on every PC
        with open(path, "rb") as f:
            return f.read(), "mp3"
    e = {"id": "x1", "time": "2026-12-24 20:50:12", "channel": "RV52", "mhz": 145.65, "place": "Test", "seconds": 9.0, "db": -30, "file": "x1.wav"}
    with open(os.path.join(d, "x1.wav"), "wb") as f:
        f.write(b"RIFFsound")
    try:
        m = M.Mail(d, send, load)
        ok &= not m.add(e, {"text": "hello", "words": say("hello")}) and m.add(e, {"text": "the IRTS news", "words": say("the IRTS news")})
        m.step()
        ok &= not out and m.state()["waiting"] == 1 and not m.state()["ready"]      # no password yet
        secret = M.protect("abcd efgh")
        ok &= "abcd" not in bytes.fromhex(secret).decode("latin-1")
        M._write(m.conf, {"to": "a@example.com", "password": secret})
        fail.append(smtplib.SMTPAuthenticationError(535, b"no"))
        ok &= m.step() == 3600 and m.state()["waiting"] == 1
        fail[0] = OSError()
        ok &= m.step() == 300 and m.state()["waiting"] == 1
        del fail[:]
        m = M.Mail(d, send, load)                                 # as after a restart
        m.step()
        m.step()
        ok &= len(out) == 1 and out[0][:3] == ("a@example.com", "abcd efgh", "IRTS mentioned on RV52, 2026-12-24 20:50") and "the IRTS news" in out[0][3] and out[0][4] == [("x1.mp3", b"RIFFsound")]
        ok &= m.state()["waiting"] == 0 and m.state()["sent"] == 1 and "example" not in str(m.state())
        del out[:]                                          # too much for one email; one too long; one deleted
        for k, n in (("a", 10), ("b", 10), ("c", 18), ("d", 0)):
            if n:
                with open(os.path.join(d, k + ".wav"), "wb") as f:
                    f.truncate(n << 20)
            m.add(dict(e, id=k, file=k + ".wav"), {"text": "IRTS", "words": say("IRTS")})
        waits = [m.step(), m.step()]
        ok &= waits == [5, 30] and [[a[0] for a in o[4]] for o in out] == [["a.mp3"], ["b.mp3"]] and m.state()["waiting"] == 0
        ok &= out[1][3].count("not attached") == 2 and "3 transmissions" in out[1][2]
    finally:
        shutil.rmtree(d)
    print("Watch list in transcripts: %s" % ("OK" if ok else "WRONG: %s" % [o[2] for o in out]))
    return ok


def password():
    """Nothing of the page is served without the password. A real server, with an
    empty folder of its own, no radio and no board."""
    import gzip, http.client, json, shutil, tempfile
    sys.path.insert(0, os.path.join(ROOT, "web"))
    import login as G
    d, port, bad = tempfile.mkdtemp(), 8479, []

    def ask(path, how="GET", body=None, cookie=None, via=None, port=port, **more):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request(how, path, body, dict({"Cookie": cookie} if cookie else {}, **({"X-Forwarded-For": via} if via else {}), **{k.replace("_", "-"): v for k, v in more.items()}))
        r = c.getresponse()
        x = r.status, r.read(), r.getheader("Set-Cookie"), r.getheader("ETag")
        c.close()
        return x

    def check(name, right):
        if not right:
            bad.append(name)
    G.set_password(d, "Test pass+1")
    G.set_password(d, "for all the world", "guest")
    with open(os.path.join(d, "log.jsonl"), "w") as f:      # one busy channel, one quiet one from before
        for i in range(400):
            c = ("V17", 145.2125) if i == 3 else ("RV54-IN", 145.075) if i == 5 else ("RV52", 145.65)
            f.write(json.dumps({"id": "t%d_%s" % (i, c[0]), "time": time.strftime("%Y-%m-%d") + " 00:%02d:%02d" % (i // 60, i % 60), "channel": c[0], "mhz": c[1],
                                "place": "", "seconds": 1, "db": -30, "file": "t%d.wav" % i, "wave": [], "ctcss": [77.0], "dtmf": ["159"], "dcs": ["023"], "carrier": 120}) + "\n")
    with open(os.path.join(d, "t5.wav"), "wb") as f:
        f.write(b"RIFF" + bytes(60))
    with open(os.path.join(d, "aircraft.jsonl"), "w") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "n": 1, "doppler": 5.0, "drift": -0.1, "db": -15, "flight": "AAA1", "km": 40, "high": 4000}) + "\n")
    with open(os.path.join(d, "beacon.jsonl"), "w") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "db": -5.0, "hz": -45.0, "heard": True, "jt65": {"text": "x"}, "meteors": 1}) + "\n")
    with open(os.path.join(d, "digital.jsonl"), "w") as f:
        for m in ("DMR", "DTMF 159"):
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "channel": "V17", "mhz": 145.2125, "mode": m}) + "\n")
    with open(os.path.join(d, "prints.jsonl"), "w") as f:
        f.write(json.dumps(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), channel="V17", seconds=2.0, db=-30, hz=100, rms=300, start=[0] * 30, tone=None)) + "\n")
    with open(os.path.join(d, "login.json")) as f:
        check("hash only", "Test" not in f.read())
    # The page asks ten things at once: all must find room to wait, even while the server is
    # busy (here: nobody answers). Windows refuses the rest, and Tailscale tells the page 502.
    q = subprocess.run([sys.executable, "-c", """if 1:
        import socket, sys
        sys.path.insert(0, sys.argv[1])
        import server
        for kind, h in (server.Server, server.Handler), (server.GuestServer, server.Guest):
            s = kind(("127.0.0.1", 0), h)
            all = [socket.create_connection(s.server_address, 0.4) for _ in range(40)]
            [c.close() for c in all]
            s.server_close()
        """, os.path.join(ROOT, "web")], env=dict(os.environ, RADIO_LOG=d), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    check("many at once", q.returncode == 0)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "web", "server.py"), "--no-start"],
                         env=dict(os.environ, RADIO_LOG=d, WEB_PORT=str(port)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                ask("/")
                break
            except OSError:
                time.sleep(0.1)
        page = ask("/")
        check("login page", page[0] == 200 and b'type="password"' in page[1] and b"/api/" not in page[1])
        for path in ("status", "log", "packets", "ft8", "cw", "iss", "activity", "audio?id=x", "other"):
            check(path, ask("/api/" + path)[0] == 401)
        check("start", ask("/api/start?gain=25", "POST")[0] == 401 and ask("/api/stop", "POST")[0] == 401)
        good = ask("/login", "POST", "password=Test+pass%2B1")
        cookie = (good[2] or "").split(";")[0]
        check("right one", good[0] == 303 and "HttpOnly" in good[2] and ask("/api/status", cookie=cookie)[0] == 200 and b"/api/status" in ask("/", cookie=cookie)[1])
        check("local", b'"local": true' in ask("/api/status", cookie=cookie)[1])
        for via in ("100.64.0.9", "127.0.0.1"):             # through Tailscale: no start or stop
            check("via " + via, b'"local": false' in ask("/api/status", cookie=cookie, via=via)[1] and ask("/api/start?gain=99", "POST", cookie=cookie, via=via)[0] == 403)
        a = ask("/api/log", cookie=cookie)
        b, v = json.loads(a[1]), json.loads(ask("/api/log?channel=RV52", cookie=cookie)[1])
        check("groups", [(g["name"], g["found"]) for g in b["groups"]] == [("RV52", 398), ("RV54-IN", 1), ("V17", 1)] and len(b["entries"]) == 52 and b["entries"][-1]["id"] == "t3_V17" and b["found"] == 400)
        check("one channel", len(v["entries"]) == 300 and v["entries"][0]["id"] == "t399_RV52" and v["found"] == 398)
        check("unchanged", ask("/api/log", cookie=cookie, If_None_Match=a[3])[:2] == (304, b""))
        z = ask("/api/status", cookie=cookie, Accept_Encoding="gzip")
        check("zipped", json.loads(gzip.decompress(z[1]))["state"] == "off")
        out = port + 1                                      # the public address
        check("public shut", [ask(x, port=out, cookie=cookie)[0] for x in ("/api/status", "/api/log", "/api/audio?id=x")] == [401] * 3)
        check("own password there", ask("/login", "POST", "password=Test+pass%2B1", port=out)[0] == 403)
        g = ask("/login", "POST", "password=for+all+the+world", port=out)
        guest = (g[2] or "").split(";")[0]
        s = ask("/api/status", port=out, cookie=guest)
        check("guest", g[0] == 303 and "Secure" in g[2] and s[0] == 200 and b'"local": false' in s[1] and json.dumps(d)[1:-1].encode() not in s[1])
        check("text elsewhere", [ask("/api/text", "POST", '{"id":"x","text":"y"}', **k)[0] for k in (dict(port=out, cookie=guest), dict(cookie=cookie, via="100.64.0.9"), {})] == [403, 403, 401])
        check("home network", [G.home(a) for a in ("192.168.0.7", "10.1.2.3", "127.0.0.1", "100.64.0.9", "via 192.168.0.7", "8.8.8.8", "x")] == [True, True] + [False] * 5)
        check("may correct", [b'"edit": true' in ask("/api/status", **k)[1] for k in (dict(cookie=cookie), dict(cookie=cookie, via="192.168.0.7"), dict(port=out, cookie=guest))] == [True, False, False])
        check("text here", [ask("/api/text", "POST", b, cookie=cookie)[0] for b in ('{"id":"../x","text":"y"}', "[]", "", '{"id":1,"text":"y"}')] == [409, 400, 400, 400])
        check("guest start", [ask(x, "POST", port=out, cookie=guest)[0] for x in ("/api/start?gain=25", "/api/stop")] == [403] * 2)
        check("lists for guests", [sorted(json.loads(ask("/api/" + x, port=out, cookie=guest)[1])) for x in ("wspr", "digital", "opening", "aircraft")] == [["entries", "furthest", "report"], ["entries"], ["entries", "now"], ["entries"]])
        shown = [[e["mode"] for e in json.loads(ask("/api/digital", **k)[1])["entries"]] for k in (dict(cookie=cookie), dict(port=out, cookie=guest))]
        check("JT65 for guests too", [["jt65" in e or "meteors" in e for e in json.loads(ask("/api/beacon", **k)[1])["entries"]] for k in (dict(cookie=cookie), dict(port=out, cookie=guest))] == [[True], [True]])
        check("distance not for guests", [("km" in e, e["flight"]) for k in (dict(cookie=cookie), dict(port=out, cookie=guest)) for e in json.loads(ask("/api/aircraft", **k)[1])["entries"]] == [(True, "AAA1"), (False, "AAA1")])
        check("meteors for guests too", [json.loads(ask("/api/meteors", **k)[1])["on"] for k in (dict(cookie=cookie), dict(port=out, cookie=guest))] == [True, True])
        check("carriers not for guests", [json.loads(ask("/api/carriers", **k)[1])["on"] for k in (dict(cookie=cookie), dict(port=out, cookie=guest))] == [True, False])
        check("digits not for guests", shown == [["DTMF 159", "DMR"], ["DMR"]])
        shown = [{k for e in json.loads(ask("/api/log", **k)[1])["entries"] for k in e} & {"ctcss", "dtmf", "dcs", "carrier"} for k in (dict(cookie=cookie), dict(port=out, cookie=guest))]
        for e, k in ((True, dict(cookie=cookie)), (False, dict(port=out, cookie=guest))):       # the inputs of repeaters
            check("inputs", e == any(c["name"] == "RV54-IN" for c in json.loads(ask("/api/status", **k)[1])["channels"]) == any(x["channel"] == "RV54-IN" for x in json.loads(ask("/api/log", **k)[1])["entries"])
                  == (ask("/api/audio?id=t5_RV54-IN", **k)[0] == 200))
        check("recordings for guests", shown == [{"ctcss", "dtmf", "dcs", "carrier"}, {"ctcss"}])
        check("satellite reports", [ask("/api/oscar", "POST", b, **k)[0] for b, k in (('{"id":"x","send":true}', dict(port=out, cookie=guest)), ('{"id":"x","send":true}', dict(cookie=cookie, via="100.64.0.9")),
                                    ('{"id":"x","send":true}', {}), ('{"id":"x","send":true}', dict(cookie=cookie)), ('{"id":"x","send":1}', dict(cookie=cookie)))] == [403, 403, 401, 409, 400]
              and json.loads(ask("/api/oscar", port=out, cookie=guest)[1]) == {"on": False, "entries": []})
        j = '{"time":"x","channel":"V17","marked":true}'
        check("interference", [ask("/api/interference", "POST", b, **k)[0] for b, k in ((j, dict(port=out, cookie=guest)), (j, dict(cookie=cookie, via="100.64.0.9")), (j, {}), (j, dict(cookie=cookie)), ("{}", dict(cookie=cookie)))] == [403, 403, 401, 409, 400]
              and [len(json.loads(ask("/api/transmitters", **k)[1])["stations"]) for k in (dict(cookie=cookie), dict(port=out, cookie=guest))] == [1, 0]
              and [ask("/api/transmissions?n=1", **k)[0] for k in (dict(cookie=cookie), dict(port=out, cookie=guest), {})] == [200, 404, 401])
        j = '{"n":1,"call":"EI0TST"}'
        check("callsign of a station", [ask("/api/station", "POST", b, **k)[0] for b, k in ((j, dict(port=out, cookie=guest)), (j, dict(cookie=cookie, via="100.64.0.9")), (j, {}), (j, dict(cookie=cookie)), ('{"n":7,"call":null}', dict(cookie=cookie)), ('{"n":true,"call":null}', dict(cookie=cookie)))] == [403, 403, 401, 200, 409, 400]
              and json.loads(ask("/api/transmitters", cookie=cookie)[1])["stations"][0]["call"] == "EI0TST")
        check("guest at home", ask("/api/status", cookie=guest)[0] == 401 and ask("/login", "POST", "password=for+all+the+world")[0] == 403)
        until, sign = cookie[8:].split(".")
        for c in ("monitor=%d.%s" % (int(until) + 1, sign), "monitor=1." + sign, "monitor=" + until, "monitor=.", "monitor=x." + sign, cookie[:-1]):
            check("forged " + c, ask("/api/status", cookie=c)[0] == 401)
        check("wrong ones", [ask("/login", "POST", "password=" + x)[0] for x in ("", "test+pass%2B1", "a", "b")] == [403] * 4)
        last = ask("/login", "POST", "password=Test+pass%2B1")
        check("others not", ask("/login", "POST", "password=Test+pass%2B1", via="100.64.0.9")[0] == 303)
        check("pause", last[0] == 403 and b"Wait" in last[1] and ask("/api/status", cookie=cookie)[0] == 200)
    finally:
        p.terminate()
        p.wait()
        shutil.rmtree(d, ignore_errors=True)
    print("Password of the page: %s" % ("OK" if not bad else "WRONG: %s" % bad))
    return not bad


def slipped(link):
    """A lost byte in the dongle's stream is noticed within 0.4 s, and only then."""
    import radiolog as R
    ok = True
    sigs = _mon.setdefault("slip", [(s, fm_channels(s, 0.42)) for s in (
        [], [(145.2125, 2.5, None)], [(145.775, 8, None)], [(144.525, 8, None), (145.5, 3, None)], [(144.95, 60, None), (145.15, 50, None), (145.2125, 2.5, None)],
        [(144.8, 2.5, None)], [(145.3, 2.5, None)], [(145.575, 2.5, None)], [(145.8, 2.5, None)],
        [(145.2875, 2.5, None), (145.725, 2.5, None)])])
    for sig, u in sigs:
        for off in (0, 1):
            r, s, n = R.Radio(link), R.Slip(), 0
            r.open()
            for i in range(off, len(u) - R.CHUNK, R.CHUNK):
                r.data(u[i:i + R.CHUNK])
            r._drain(0)
            r.ask(7, 0, r.session)
            # APRS must not open S12, its mirror; signals on the channels themselves must, in a good stream.
            r.ask(3, 0, r.session)
            heard = {R.CHANNELS[b[0]][0] for b in r.fetch_audio() if b[0] != R.SSB}
            want = {144.8: set(), 145.3: {"S12"}, 145.575: {"S23"}, 145.8: {"ISS-V"}, 145.2875: {"V23", "RV58"}}.get(sig[0][0]) if sig else None
            # Off by a byte the first four are pairs, of which neither may open; the last two have no channel opposite.
            if want is not None and (heard != want if not off else sig[0][0] != 145.2875 and heard):
                ok = False
                print("mirror test: %s, %d bytes off: heard on %s" % (sig, off, heard))
            # The case with 60 is the overload that 144.950 causes: it must not count.
            if s.add(r.slip) != (off == 1 and bool(sig) and sig[0][1] < 60):
                ok = False
                print("slip test: %s, %d bytes off: %08x" % (sig, off, r.slip))
    print("Lost byte in the dongle's stream noticed: %s" % ("OK" if ok else "WRONG"))
    return ok


_mon = {}


def expiry():
    """Recordings over 10 days old go; newer ones, other files and odd lines stay."""
    import json, tempfile, time, radiolog as R
    with tempfile.TemporaryDirectory() as d:
        now = time.time()
        outside = os.path.join(d, "outside.wav")
        folder = os.path.join(d, "radio")
        os.makedirs(folder)
        open(outside, "w").close()
        lines = []
        for name, days in (("old", 10.1), ("new", 9.9), ("today", 0)):
            os.makedirs(os.path.join(folder, name))
            open(os.path.join(folder, name, "a.wav"), "w").close()
            lines.append(json.dumps({"id": name, "file": name + "/a.wav",
                                     "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 86400 * days))}))
        lines += [json.dumps({"id": "bad", "file": "../outside.wav", "time": "2000-01-01 00:00:00"}), "{cut sho"]
        open(os.path.join(folder, "note.txt"), "w").close()
        with open(os.path.join(folder, "log.jsonl"), "w") as f:
            f.write("\n".join(lines) + "\n")
        lg = R.Log(folder)
        end = time.time() + 5
        while len(lg.entries) > 3 and time.time() < end:
            time.sleep(0.02)
        with lg.lock, open(lg.path) as f:
            left = f.read().split("\n")[:-1]
        ok = (left == lines[1:] and [e["id"] for e in lg.entries] == ["new", "today", "bad"]
              and sorted(os.listdir(folder)) == ["log.jsonl", "new", "note.txt", "stations.db", "today"] and os.path.exists(outside))
    print("Recordings over 10 days old deleted, the rest kept: %s" % ("OK" if ok else "WRONG"))
    return ok


def oscar():
    """Satellite reports, against a server of our own on this PC. Nothing is sent to OscarWatch."""
    import http.server, json, tempfile, threading, mentions, oscarwatch as O, radiolog as R

    def frame(names, used=()):
        b = b""
        for i, c in enumerate(names):                       # to, from, via ...
            b += bytes(ord(x) << 1 for x in c.ljust(6)) + bytes([0x60 | (0x80 if i in used else 0) | (i == len(names) - 1)])
        return b + b"\x03\xf0=x"
    got, code = [], [201]

    class S(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.headers["Authorization"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(code[0])
            if code[0] == 302:
                self.send_header("Location", "/other")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def do_GET(self):                                   # only if a redirect was followed
            got.append(self.path)
            self.send_error(500)

        def log_message(self, *a):
            pass
    t0 = 1798268400                                         # 2026-12-26 07:00:00 UTC
    with tempfile.TemporaryDirectory() as d, http.server.HTTPServer(("127.0.0.1", 0), S) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        k, height = R.Packets(d), {"ISS": 20, "SONATE-2": 20}
        o = k.oscar
        o.url = "http://127.0.0.1:%d/api/v1/" % srv.server_port
        o.up = {s: (lambda at, s=s: height[s]) for s in height}
        relayed = frame(["CQ", "EI0AA", "RS0ISS"], {2})
        k.add(relayed, 1, t0)
        ok = o.state() == {"on": False, "auto": False, "error": None, "entries": []}      # no token: off
        mentions._write(o.conf, {"token": mentions.protect("7|secret")})
        k.add(relayed, 0, t0)                               # 144.800 MHz
        k.add(frame(["CQ", "EI0AA", "RS0ISS"]), 1, t0)      # only asks for it, not repeated
        k.add(frame(["CQ", "EI0AA", "EI0DG"], {2}), 1, t0)  # another repeater
        k.add(b"\x96" * 42, 1, t0)                          # no addresses
        height["ISS"] = -1
        k.add(relayed, 1, t0)                               # below the horizon
        height["ISS"] = None
        k.add(relayed, 1, t0)                               # not known
        height["ISS"] = 20
        ok &= o.state()["entries"] == []
        k.add(frame(["CQ", "RS0ISS"]), 1, t0)               # its own beacon ...
        ok &= [(e["mode"], e["status"], e["state"]) for e in o.state()["entries"]] == [("Packet", "telemetry_only", "waiting")]
        for i in range(3):
            k.add(relayed, 1, t0 + 60 + i)                  # ... then the relay: one report, the better one
        k.add(frame(["CQ", "RS0ISS"]), 1, t0 + 90)
        good = {"sync": 95, "h": 200}
        for c, p in (("SSTV", good), ("CSS", good), ("ISS-V", {"sync": 20, "h": 200}), ("ISS-V", {"sync": 95, "h": 9}), ("ISS-V", good), ("ISS-V", good), ("SONATE", good)):
            o.picture(c, p, t0 + 120)
        e = o.state()["entries"]
        ok &= [(x["satellite"], x["mode"], x["status"], x["state"]) for x in e] == [
            ("SONATE-2", "SSTV", "on", "waiting"), ("ISS", "SSTV (VHF)", "on", "waiting"), ("ISS", "Packet", "on", "waiting")]
        ok &= o.step(t0 + 200) == 60 and got == []          # nothing leaves without the click
        ok &= o.decide(e[2]["id"], True) is None and o.decide(e[0]["id"], False) is None and bool(o.decide(e[0]["id"], True))
        ok &= o.step(t0 + 200) == 2 and o.step(t0 + 200) == 60 and got == [("/api/v1/satellite-status/reports", "Bearer 7|secret", {
            "satellite": "ISS", "mode": "Packet", "status": "on", "observed_at": "2026-12-26T07:01:00Z", "client": O.CLIENT})]
        # Without the click; a day later is another pass. Faults: said, and tried again, but not what they refuse.
        mentions._write(o.conf, {"token": mentions.protect("7|secret"), "auto": True})
        k.add(frame(["CQ", "EI0AA", "DP0SNX"], {2}), 1, t0 + 86400)
        for c, wait, word in ((302, 600, "302"), (500, 600, "500"), (401, 3600, "token"), (403, 3600, "gridsquare")):
            code[0] = c
            ok &= o.step(t0 + 86500) == wait and word in o.state()["error"] and o.state()["entries"][0]["state"] == "ready"
        code[0] = 422
        ok &= o.step(t0 + 86500) == 2 and o.state()["entries"][0]["state"] == "refused" and len(got) == 6 and "/other" not in got
        k.add(relayed, 1, t0 + 86400)
        ok &= o.step(t0 + 9 * 86400) == 60 and len(got) == 6 and {x["state"] for x in o.state()["entries"]} == {"too old", "refused", "sent", "discarded"}
        ok &= "secret" not in json.dumps(o.state()) + open(o.conf).read()
        srv.shutdown()
    print("Satellite reports to OscarWatch, only what was heard, one in a pass, after the click: %s" % ("OK" if ok else "WRONG"))
    return ok


def loads():
    """Core 0 at 64% and core 5 at 40% for 6 hours: right all the time, also when the counts
    begin again at 0 (core 0 after 3 h, core 5 after 4.9 h); then a change shows within a minute."""
    import radiolog as R
    l, ok, turns, was, busy = R.Load(), True, 0, 0, [2 ** 31, 5]
    for t in range(1, 6 * 3600 + 61):
        share = (0.64, 0.4) if t <= 6 * 3600 else (0.1, 0.4)
        busy = [b + s * 625e6 / 1024 for b, s in zip(busy, share)]
        now = [int(b) & 0xFFFFFFFF for b in busy]
        turns, was = turns + (now[0] < was), now[0]
        got = l.add(t, now)
        if 1 < t <= 6 * 3600:
            ok &= abs(got[0] - 64) < 0.11 and abs(got[1] - 40) < 0.11
    ok = ok and turns == 2 and abs(got[0] - 10) < 0.11 and len(l.old) < 70
    print("Load of the cores while the DSP's counts begin again (%d times): %s" % (turns, "OK" if ok else "WRONG"))
    return ok


def crowd():
    """A station that beacons all day does not push satellite packets or other stations off the page."""
    import tempfile, radiolog as R
    with tempfile.TemporaryDirectory() as d:
        p = R.Packets(d)
        for i, (who, ch) in enumerate([("DL0AA", 1), ("EI0BB", 0)] + [("EI0CC", 0)] * 300):
            p.put({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "mhz": R.PACKETS[ch][1], "from": who, "path": "", "info": str(i)}, time.time())
        e, s = p.shown()
        ok = [x["info"] for x in e] == [str(i) for i in range(301, 281, -1)] + ["1", "0"] and [(x["from"], x["n"]) for x in s] == [("EI0CC", 300), ("EI0BB", 1)]
    print("APRS list with a station that beacons all day: %s" % ("OK" if ok else "WRONG"))
    return ok


def wordless():
    """No words: the recording goes, with its line. Words, and channels with pictures: it stays."""
    import json, tempfile, threading, training, radiolog as R
    with tempfile.TemporaryDirectory() as d:
        w = lambda s: [[i, i + 1, x] for i, x in enumerate(s.split())]
        cases = [("a", "V17", "", 0.1, 1), ("b", "V17", "... -", 0.1, 1), ("c", "V17", "Go ahead.", 0.5, 0), ("d", "V17", "Thank you very much.", 0.4, 1),
                 ("e", "V17", "Thank you very much.", 0.1, 0), ("f", "RV62", "Thank you, Mark.", 0.5, 0), ("g", "SSB", "", 0.5, 1), ("h", "NET", "", 0.5, 0), ("i", "RV54-IN", "", 0.5, 0)]
        cases += [(c, c, s, 0.5, 0) for c in ("SSTV", "ISS-V", "SONATE", "CSS") for s in ("",)]
        with open(os.path.join(d, "log.jsonl"), "w") as f:
            for k, c, _, _, _ in cases:
                open(os.path.join(d, k + ".wav"), "w").close()
                f.write(json.dumps({"id": k, "channel": c, "file": k + ".wav", "time": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n")
        lg = R.Log(d)
        t = R.Transcriber.__new__(R.Transcriber)
        t.log = lg
        ok = [t._wordless(k, {"words": w(s), "hiss": h}) for k, _, s, h, _ in cases] == [bool(x[4]) for x in cases]
        stay = [x[0] for x in cases if not x[4]]
        # A text cleared by the user: the same, and the copy for training goes too. Not where pictures are sent.
        t.lessons, t.writing, copy = training.Lessons(d), threading.Lock(), os.path.join(d, "training", "f.wav")
        t.lessons.keep("f", os.path.join(d, "f.wav"), "Thank you", "Mark")
        ok &= os.path.exists(copy) and t.edit("f", " .") is None and not os.path.exists(copy) and not t.lessons.pairs and bool(t.edit("SSTV", ""))
        stay.remove("f")
        with open(lg.path) as f:
            ok &= [json.loads(x)["id"] for x in f] == [e["id"] for e in lg.entries] == stay
        ok &= sorted(n for n in os.listdir(d) if n.endswith(".wav")) == sorted(k + ".wav" for k in stay)
    print("Recordings without words deleted, not where pictures are sent: %s" % ("OK" if ok else "WRONG"))
    return ok


def pictures():
    """SSTV: pictures the decoder's own transmitter made, sent through the log as the DSP
    gives them: weak, with Doppler, a fade, lost blocks. And what is not a picture."""
    import array, subprocess, tempfile, time, zlib, export, sstv as S, zipfile, radiolog as R
    w, h, ok, rnd = 320, 240, True, random.Random(8)
    colours = ((255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0))

    def scene(h):
        return b"".join(bytes(colours[(x // 40 + y // 60) % 8]) for y in range(h) for x in range(w))

    def unpack(b):                                      # a PNG as sstv.py writes it
        at, z = 8, b""
        while at < len(b):
            n, kind = struct.unpack(">I4s", b[at:at + 8])
            z += b[at + 8:at + 8 + n] if kind == b"IDAT" else b""
            assert zlib.crc32(b[at + 4:at + 8 + n]) == struct.unpack(">I", b[at + 8 + n:at + 12 + n])[0]
            at += 12 + n
        z = zlib.decompress(z)
        w, h = struct.unpack(">II", b[16:24])
        return w, h, b"".join(z[y * (3 * w + 1) + 1:(y + 1) * (3 * w + 1)] for y in range(h))

    def error(a, b):
        return sum(abs(x - y) for x, y in zip(a[::7], b[::7])) / max(1, len(a[::7]))

    def send(lg, c, x, doppler, fade=(), lost=(), tail=100):
        """x: sound, 10000 = 3 kHz of deviation. doppler: Hz at the start and the end. 1311 is 1 kHz."""
        n = len(x) // 320
        for b in range(n + tail):
            weak = b >= n or b in fade
            if b in lost:
                continue
            f = 1.311 * (doppler[0] + (doppler[1] - doppler[0]) * b / n)
            pcm = [rnd.gauss(0, 9000) if weak else f + 0.393 * v + rnd.gauss(0, 600) for v in x[320 * b:320 * b + 320] or [0] * 320]
            lg.add(c, 0 if weak else 1, 1000 + b, 1000, array.array("h", [int(max(-32768, min(32767, v))) for v in pcm]))
            lg.tick(1000 + b)

    c = {R.CHANNELS[i][0]: i for i in R.PICTURES}
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        raw = os.path.join(d, "x.rgb")
        for name, mode, rows, skip, doppler, fade, lost in (
                ("ISS-V", "Robot 36", 240, 0, (5000, -5000), range(500, 620), range(900, 903)),
                ("SSTV", "Martin 2", 256, 20, (0, 0), (), ())):
            with open(raw, "wb") as f:
                f.write(scene(rows))
            x = array.array("h", subprocess.run([S.PROGRAM, "-tx", mode, str(R.FS), raw, str(skip)], stdout=subprocess.PIPE).stdout)
            send(lg, c[name], x, doppler, fade, lost)
            lg.finish()
            p = lg.pictures()[:1]
            if not p or p[0]["mode"] != mode or p[0]["header"] == bool(skip) or p[0]["channel"] != name or len(lg.pictures()) != len(lg.entries):
                ok = False
                print("SSTV: %s not found: %s, %s" % (mode, lg.entries and lg.entries[-1].get("pictures"), dict(lg.counts)))
                continue
            e = lg.entries[-1]
            with open(R.picture(os.path.join(d, e["file"]), 1), "rb") as f:
                pw, ph, rgb = unpack(f.read())
            want, row = scene(rows), 3 * w
            if skip:                                    # which part of it? where it fits best
                err = min(error(rgb, want[row * k:]) for k in range(rows - ph + 1))
            else:                                       # without the fade: rows 80 to 110
                err = max(error(rgb[:row * 78], want), error(rgb[row * 112:], want[row * 112:]))
            fine = (pw, p[0]["of"]) == (w, rows) and ph >= (rows if not skip else 150) and err < 30
            ok &= fine
            print("SSTV %s on %s, %s: %d of %d lines, mean error %.1f of 255: %s" % (
                mode, name, "without its start" if skip else "Doppler 5 kHz, a fade of 3 s", ph, rows, err, "OK" if fine else "WRONG"))
        # A picture that the decoder missed: its sound is kept whole, not taken for CW.
        with tempfile.TemporaryDirectory() as d2:
            l2, was = R.Log(d2), S.pictures
            S.pictures = lambda pcm, rate: []
            try:
                send(l2, c["SONATE"], x, (3000, -3000))
                l2.finish()
            finally:
                S.pictures = was
            missed = bool(l2.entries) and abs(l2.entries[0]["seconds"] - len(x) / R.FS) < 0.5
        noise = lambda a: [int(rnd.gauss(0, a)) for _ in range(R.FS * 20)]
        block = lambda x: [(1, x[i:i + 320]) for i in range(0, len(x) - 319, 320)]
        cwtone = [int(9000 * math.sin(2 * math.pi * 1500 * i / R.FS)) * (i // 1000 % 3 > 0) for i in range(R.FS * 20)]
        missed &= [R.like_sstv(block(v)) for v in ([a + b for a, b in zip(x, noise(3000))], speech() * 4, noise(9000), cwtone)] == [True, False, False, False]
        ok &= missed
        print("SSTV that was not decoded is kept: %s" % ("OK" if missed else "WRONG"))
        # A picture with its recording in an export, and gone with it after 10 days.
        z = export.build(lg, "2000-01-01 00:00:00", "2099-01-01 00:00:00")
        with zipfile.ZipFile(z) as f:
            names, page = f.namelist(), f.read("report.html").decode()
            ok &= sum(n.startswith("pictures/") and n in page for n in names) == 2 and f.read("SHA256SUMS.txt").count(b".png") == 2
        os.remove(z)
        ok &= not [1 for e in lg.entries if R.Transcriber._next.__get__(NoText(lg))()]
        before = sum(n.endswith(".png") for _, _, f in os.walk(d) for n in f)
        lg.expire(time.time() + 11 * 86400)
        ok &= before == 2 and not lg.entries and not sum(n.endswith(".png") for _, _, f in os.walk(d) for n in f)
        # Voice on these channels is kept as voice; tones and noise are no pictures.
        v = speech()
        v = [int(9000 * s / max(1, max(map(abs, v)))) for s in v]
        send(lg, c["ISS-V"], v * 3, (3400, 3000), tail=300)
        lg.finish()
        ok &= len(lg.entries) == 1 and "pictures" not in lg.entries[0]
        send(lg, c["SSTV"], [int(10000 * math.sin(2 * math.pi * 1200 * i / R.FS)) for i in range(R.FS * 15)], (0, 0))
        send(lg, c["SSTV"], [int(max(-30000, min(30000, rnd.gauss(0, 9000)))) for i in range(R.FS * 40)], (0, 0))
        lg.finish()
        ok &= not lg.pictures() and not lg.counts["errors"]
    print("SSTV pictures, export, deleting, voice and noise: %s" % ("OK" if ok else "WRONG"))
    return ok


def flights():
    """The Doppler shift by way of an aircraft, against the change of the whole way in 0.2 s, with a receiver whose clock is wrong; the right flight of
    three is found, and none when none or two fit. What a receiver may send that is not as it should be does no harm."""
    import json, tempfile, adsb as F, radiolog as R
    bad, here, t0 = [], (53.0, -7.0, 110), 1.8e9
    R0 = 6371000.0

    def way(lat, lon, h):
        """On a round earth, m."""
        def at(a, o, z):
            a, o = math.radians(a), math.radians(o)
            return (R0 + z) * math.cos(a) * math.cos(o), (R0 + z) * math.cos(a) * math.sin(o), (R0 + z) * math.sin(a)
        return math.dist(at(lat, lon, h), at(*here)) + math.dist(at(lat, lon, h), at(*F.BEACON))

    def plane(t, name, lat, lon, gs, track, up, feet):
        """Where it is t s after the start, straight on."""
        d = gs * 0.514444 * t / R0
        return {"hex": name.lower(), "flight": name + "  ", "lat": lat + math.degrees(d * math.cos(math.radians(track))), "lon": lon + math.degrees(d * math.sin(math.radians(track)) / math.cos(math.radians(lat))),
                "alt_geom": feet + up * t / 60, "gs": gs, "track": track, "baro_rate": up, "seen_pos": 1.5}
    all = [("AAA1", 53.55, -7.1, 420, 115, 1500, 14000), ("BBB2", 53.9, -6.2, 450, 280, 0, 36000), ("CCC3", 53.2, -7.4, 300, 60, -900, 9000)]
    f = F.Flights({"url": "", "lat": here[0], "lon": here[1]})
    f.here = here
    for t in range(0, 121, 5):
        f.add({"now": t0 - 1771 + t, "aircraft": [plane(t - 1.5, *a) for a in all] + [{"hex": "dead"}, {"hex": "x", "lat": 53, "lon": -7, "alt_baro": "ground", "gs": 3, "track": 0, "seen_pos": 1}, {"lat": None, "lon": 1, "gs": 1, "track": 1, "seen_pos": 0}]}, t0 + t)
    seen = {e[4]: e for e in f.expected(t0 + 60)}
    for a in all:
        w = [way(*(lambda q: (q["lat"], q["lon"], q["alt_geom"] * 0.3048))(plane(t, *a))) for t in (59.9, 60.1, 69.9, 70.1, 49.9, 50.1)]
        hz, after, before = (-(w[i + 1] - w[i]) / 0.2 / (299792458 / 144.482e6) for i in (0, 2, 4))
        e = seen.get(a[0])
        if not e or abs(e[0] - hz) > 2 or abs(e[1] - (after - before) / 20) > 0.05:          # the true earth is not round
            bad.append("%s: %.1f Hz, %.2f Hz/s, not %s" % (a[0], hz, (after - before) / 20, e))
            continue
        got = f.find(t0 + 60, e[0] + 1.5, e[1] + 0.05)
        if not got or got["flight"] != a[0]:
            bad.append("%s: %s" % (a[0], got))
    a = seen["AAA1"]
    if len(seen) != 3 or f.find(t0 + 60, a[0] + 9, a[1]) or f.find(t0 + 60, a[0], a[1] + 0.5) or f.find(t0 + 400, a[0], a[1]):
        bad.append("one that is not there")
    twin = F.Flights({"url": "", "lat": here[0], "lon": here[1]})
    for t in range(0, 121, 5):
        twin.add({"now": t0 + t, "aircraft": [plane(t - 1.5, *all[0]), dict(plane(t - 1.5, *all[0]), hex="z", flight="ZZZ9")]}, t0 + t)
    if twin.find(t0 + 60, a[0], a[1]):
        bad.append("two that fit")
    for t in range(125, 246, 5):                        # its clock is put right
        f.add({"now": t0 + t, "aircraft": [plane(t - 1.5, *a) for a in all]}, t0 + t)
    e = {e[4]: e for e in f.expected(t0 + 180)}
    if len(e) != 3 or (f.find(t0 + 180, *e["BBB2"][:2]) or {}).get("flight") != "BBB2":
        bad.append("after its clock was put right: %s" % e)
    f.add({"now": t0, "aircraft": []}, t0 + 9000)
    if f.tracks:
        bad.append("kept too long")
    with tempfile.TemporaryDirectory() as d:
        off = F.station(d)
        for s, want in (({"adsb": {"url": "http://127.0.0.1:1/"}, "aprsis": {"lat": 1, "lon": 2}}, {"url": "http://127.0.0.1:1", "lat": 1, "lon": 2}), ({"adsb": {"url": "file:///x", "lat": 1, "lon": 2}}, None), ({"adsb": {"url": "http://x"}}, None), ({}, None)):
            with open(os.path.join(d, "station.json"), "w") as g:
                json.dump(s, g)
            if F.station(d) != want or off:
                bad.append("settings %s" % s)
        log = R.AircraftLog(d)
        for i, name in enumerate(("AAA1", None, "BBB2", "AAA1")):
            log.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0 + 30 * i)), "n": 1, "doppler": 5.0 - i, "drift": -0.1, "db": -15, "flight": name, "km": name and 40 + i, "high": name and 4000}, t0)
        s = R.AircraftLog(d).shown()[0]
        if (s["flight"], s["km"], s["high"]) != ("AAA1", 43, 4000):
            bad.append("shown %s" % s)
    print("Flights by ADS-B: %s: %s" % (", ".join("%s %+.1f Hz %+.2f Hz/s" % (e[4], e[0], e[1]) for e in seen.values()), "WRONG: " + "; ".join(bad) if bad else "OK"))
    return not bad


def jt65b():
    """JT65B: the tones of a message against those received off the air from GB3NGI, 2026-12-26 14:04, and a message packed here from the description;
    then a decode in noise at -20 dB, and none from noise alone."""
    import beacon as B, jt65 as J
    rnd, bad = random.Random(6), []

    def packed(s):
        """13 characters to 12 symbols, from "The JT65 Communications Protocol": 5, 5 and 3 characters in base 42, the last three in 15 bits and a bit of each other."""
        v = [functools.reduce(lambda n, c: 42 * n + "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ +-./?".index(c), p, 0) for p in (s.ljust(13)[:5], s.ljust(13)[5:10], s.ljust(13)[10:])]
        n = (2 * v[0] + (v[2] >> 15 & 1)) << 44 | (2 * v[1] + (v[2] >> 16)) << 16 | 0x8000 | v[2] & 0x7FFF
        return [n >> 6 * i & 63 for i in range(11, -1, -1)]
    air = [30, 15, 37, 10, 61, 1, 43, 9, 56, 53, 59, 16, 9, 3, 19, 25, 54, 33, 44, 4, 19, 61, 15, 36, 8, 20, 42, 43, 37, 59, 61, 7, 9, 59, 12, 16, 12, 54, 56, 16, 43, 18, 60, 18, 15, 50, 30, 39,
           18, 53, 12, 18, 16, 17, 17, 30, 40, 36, 18, 1, 38, 25, 31]
    m = packed("GB3NGI IO65VB")
    if [t - 2 for t in J.tones(m) if t] != air or J.text(m) != "GB3NGI IO65VB":
        bad.append("not as received")
    # 28 bits for each callsign, 16 for the locator: K1ABC W9XYZ EN37 of the WSJT-X manual, worked out by hand from the description
    alnum = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ "

    def call(c):
        c = (c if c[2].isdigit() else " " + c).ljust(6)
        n = alnum.index(c[0])
        for x, base, off in zip(c[1:], (36, 10, 27, 27, 27), (0, 0, 10, 10, 10)):
            n = n * base + alnum.index(x) - off
        return n
    square = lambda s: ((180 - ((ord(s[0]) - 65) * 20 + int(s[2]) * 2 - 180)) // 2 - 1) * 180 + (ord(s[1]) - 65) * 10 + int(s[3])
    for loc, g in (("EN37", square("EN37")), ("IO53", square("IO53")), ("RRR", 180 * 180 + 63), ("-15", 180 * 180 + 16)):
        v = call("K1ABC") << 44 | call("W9XYZ") << 16 | g
        v = J.text([v >> 6 * i & 63 for i in range(11, -1, -1)])
        if v != "K1ABC W9XYZ " + loc:
            bad.append("K1ABC W9XYZ %s: %s" % (loc, v))
    n, got = int(50 * B.RATE), []
    for db in (-20, None):
        x, a, ph, send = [], math.sqrt(9800 * 2500 / B.RATE * 10 ** ((db or 0) / 10)) if db else 0, 0.0, J.tones(packed("TEST DE EI0T"))
        for k in range(n):
            i = int((k / B.RATE - 1.3) // J.SYMBOL)
            on = 0 <= i < 126
            ph += 2 * math.pi * (-270.2 + (send[i] * J.TONE if on else 0)) / B.RATE
            x.append(complex(rnd.gauss(0, 70), rnd.gauss(0, 70)) + (a * cmath.exp(1j * ph) if on else 0))
        got.append(J.decode(x, -269.5, B.RATE))
    if not got[0] or got[0]["text"] != "TEST DE EI0T" or abs(got[0]["snr"] + 20) > 2 or abs(got[0]["dt"] - 0.3) > 0.1 or abs(got[0]["hz"] + 270.2) > 1 or got[1]:
        bad.append("in noise: %s" % got)
    print("JT65: %s: %s" % (got[0], "WRONG: " + "; ".join(bad) if bad else "OK"))
    return not bad


def pings():
    """Meteors beside the beacon's carrier: one beside it and one on it are found; bursts of noise, slow fading, an aircraft and noise are not."""
    import tempfile, beacon as B, meteor as M, radiolog as R
    rnd, bad, n = random.Random(12), [], int(120 * B.RATE)
    amp = lambda db: math.sqrt(9800 * 500 / B.RATE * 10 ** (db / 10.0))

    def cycle(bursts=(), noise=(), fade=False, plane=False):
        """bursts: (s, length in s, Hz from the beacon, dB)."""
        x = []
        for k in range(n):
            t = k / B.RATE
            on, a = 64 < t < 90 or 103 < t, amp(-5) * (0.35 + 0.65 * math.sin(2 * math.pi * t / 14) ** 2 if fade else 1)
            v = a * cmath.exp(2j * math.pi * -45 * t) if on else 0
            for at, long, hz, db in bursts:
                if at <= t < at + 5 * long:
                    v += amp(db) * math.exp(-(t - at) / long) * cmath.exp(2j * math.pi * (hz - 45) * t)
            if plane and on:
                v += amp(-14) * cmath.exp(2j * math.pi * (-15 * t - 0.15 * (t - 77) ** 2))
            s = 230 if any(a <= t < b for a, b in noise) else 70
            x.append(v + complex(rnd.gauss(0, s), rnd.gauss(0, s)))
        return x
    got = M.pings(cycle([(72.0, 0.2, 31, 4), (110.0, 0.25, 0, 14)]), -45.2)
    if len(got) != 2 or abs(got[0]["at"] - 72.1) > 0.25 or abs(got[0]["hz"] - 31) > 7 or abs(got[1]["at"] - 110.1) > 0.25 or got[1]["hz"] or not all(150 < e["ms"] < 900 for e in got):
        bad.append("meteors: %s" % got)
    for what, kw in (("noise bursts", dict(noise=[(70, 70.5), (80, 80.3), (108, 108.7)])), ("fading", dict(fade=True)), ("aircraft", dict(plane=True)), ("nothing", {})):
        none = M.pings(cycle(**kw), -45.2)
        if none:
            bad.append("%s: %s" % (what, none))
    with tempfile.TemporaryDirectory() as d:
        log = R.MeteorLog(d)
        for i in range(30):
            log.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1.8e9 - 3600 * i)), "ms": 200, "hz": 0, "db": 20}, 1.8e9)
        s, few = log.shown([{"meteors": 0}] * 300 + [{"meteors": None}] * 50, 1.8e9), log.shown([{"meteors": 1}] * 20, 1.8e9)
        if not 24 <= s["day"] <= 25 or s["minutes"] != 190 or abs(s["hour"] - s["day"] / 190 * 60) > 0.1 or few["hour"] is not None:
            bad.append("counts")
    print("Meteors that reflect GB3NGI: %s: %s" % (got, "WRONG: " + "; ".join(bad) if bad else "OK"))
    return not bad


def scatter():
    """Aircraft beside the beacon's carrier: one that crosses the path is found, on both sides, as one; a carrier alone, a whistle, hum on
    both sides and a line that rises are not."""
    import tempfile, aircraft as A, beacon as B, radiolog as R
    rnd, bad, n, day = random.Random(8), [], R.BeaconLog.CYCLE, 1798200000 // 120 * 120
    noise = [complex(rnd.gauss(0, 70), rnd.gauss(0, 70)) for _ in range(n)]
    amp = lambda db: math.sqrt(9800 * 500 / B.RATE * 10 ** (db / 10.0))

    def cycle(lines):
        """The carrier at -5 dB and lines of (dB, Hz from it at 77.25 s, Hz/s, with the carrier only)."""
        rnd.shuffle(noise)
        x, all = list(noise), [(-5, 0, 0, True)] + lines
        for db, hz, slope, keyed in all:
            a, first = amp(db), rnd.random() * 6
            for k in range(n):
                t = k / B.RATE
                if not keyed or 64 < t < 90 or 103 < t:
                    x[k] += a * cmath.exp(1j * (first + 2 * math.pi * ((hz - 45) * (t - 77.25) + slope / 2 * (t - 77.25) ** 2)))
        return x
    for bin in [-340, -339, 339, 340] + list(range(-341, 342, 11)):        # a line anywhere, also at both ends of what is searched
        f = [[1.0 + (6 if j == 445 + bin else 0) for j in range(891)] for _ in range(60)]
        got = [round(h / A.BIN) for _, h, _ in A.lines(f, 2.45)]
        if got[:1] != ([bin] if 7 < abs(bin) <= int(A.FAR / A.BIN) else []):
            bad.append("line at %d: %s" % (bin, got))
    with tempfile.TemporaryDirectory() as d:
        log = R.AircraftLog(d)
        for i, (what, lines) in enumerate((("the carrier alone", []), ("a whistle", [(-15, 60, 0, False)]), ("hum", [(-15, 50, 0, True), (-15, -50, 0, True)]), ("a rising line", [(-14, -90, 0.6, True)]))):
            log.look(cycle(lines), -45.2, day + 120 * i)
            if log.list:
                bad.append("%s: %s" % (what, log.list))
                log.list = []
        log.look(cycle([(-19, 14, -0.3, True), (-17, -120, -1.0, True)]), -45.2, day + 1200)       # -14 and -12 dB from the carrier
        log.look(cycle([(-19, 14 - 0.3 * 120, -0.3, True)]), -45.2, day + 1320)
        got = R.AircraftLog(d).shown()
    near = lambda e, a, b, drift, db: abs(e["from"] - a) < 1.6 and abs(e["to"] - b) < 1.6 and abs(e["drift"] - drift) <= 0.15 and abs(e["db"] - db) <= 2
    one = [e for e in got if near(e, -120, -120 - 34.5, -1.0, -12)]
    two = [e for e in got if near(e, 14, 14 - 0.3 * 154.5, -0.3, -14)]
    cross = time.strftime("%H:%M", time.localtime(day + 1200 + 77.25 + 14 / 0.3))
    if len(got) != 2 or not one or not two or not 3 <= two[0]["seen"] <= 4 or abs(int(two[0]["crossed"][-2:]) - int(cross[-2:])) % 58 > 1 or one[0]["seen"] != 2:
        bad.append("aircraft %s" % got)
    print("Aircraft beside GB3NGI: %s" % ("WRONG: " + "; ".join(bad) if bad else "OK"))
    return not bad


def beacons():
    """GB3NGI in noise by its published times: found where it is, at its strength. Noise,
    a carrier that never stops and a beacon with other times are not taken for it."""
    import array, tempfile, time, beacon as B, radiolog as R
    rnd, ok, n = random.Random(5), True, R.BeaconLog.CYCLE
    noise = [complex(rnd.gauss(0, 70), rnd.gauss(0, 70)) for _ in range(n)]            # power 9800
    day = 1798200000 // 120 * 120

    def cycle(db, hz, kind):
        amp, x, ph = math.sqrt(9800 * 500 / B.RATE * 10 ** (db / 10.0)), [], 0.0
        sync = [rnd.random() < 0.5 for _ in range(126)]
        tones = [0 if s else 2 + rnd.randrange(64) for s in sync]
        keys = [rnd.random() < 0.5 for _ in range(3000)]
        for k in range(n):
            t = k / B.RATE + (60 if kind == "late" else 0)
            t = t - 120 if t >= 120 else t
            on, f = kind != "none", hz
            if kind in ("beacon", "late"):
                if 1 <= t < 47.8:
                    f += 1270.46 - 1500 + 5.383 * tones[min(125, int((t - 1) / 0.37152))]
                elif t < 52 or 63 < t < 64 or 102 < t < 103:
                    on = False
                elif t < 63 or 90 < t < 102:
                    on = keys[int(t * 25)]
            ph += 2 * math.pi * f / B.RATE
            x.append(noise[k] + (amp * cmath.exp(1j * ph) if on else 0))
        return x
    with tempfile.TemporaryDirectory() as d:
        log = R.BeaconLog(d)
        for i, (db, hz, kind) in enumerate(((-15, -48.0, "beacon"), (10, 90.0, "beacon"), (0, 0, "none"), (10, 20.0, "carrier"), (0, 20.0, "late"))):
            rnd.shuffle(noise)
            x = cycle(db, hz, kind)
            start = day + 240 * i - 3.3                 # the DSP began 3.3 s before; only every other cycle, so that each ends
            for b in range(7, int((123.3 + 4) / R.BLOCK_S), 8):
                at = int(round((start + (b - 7) * R.BLOCK_S - day - 240 * i) * B.RATE))
                if b % 800 == 7 and b > 700:            # a lost packet
                    continue
                part = [x[k] if 0 <= k < n else 0j for k in range(at, at + 160)]
                log.add(b, array.array("h", [int(v) for z in part for v in (z.real, z.imag)]), start)
            end = time.time() + 20
            while len(log.list) <= i and time.time() < end:
                time.sleep(0.02)
            e = log.list[-1] if len(log.list) == i + 1 else {}
            fine = e.get("heard") == (kind == "beacon") and (kind != "beacon" or (abs(e["db"] - db) < 1.2 and abs(e["hz"] - hz) < 0.8))
            ok &= fine
            print("Beacon, %s at %d dB, %+d Hz: %s: %s" % (kind, db, hz, e or "no entry", "OK" if fine else "WRONG"))
        # The dongle's offset: the middle of the last hour, else of the last 5; 0 if never heard.
        log.list = [{"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(day + 120 * i)), "db": 0, "hz": hz, "heard": hz is not None}
                    for i, hz in enumerate((-60.0,) * 40 + (-40.0, None, -42.0, -300.0, -41.0) * 5)]
        fine = [log.offset(day + 120 * 70), log.offset(day + 120 * 65 + 1500), log.offset(day + 1e6)] == [-41.0, -41.0, -41.0]
        log.list = log.list[1 + 40:42]
        fine &= log.offset(day) == 0.0
        print("Offset of the dongle: %s" % ("OK" if fine else "WRONG"))
        ok &= fine
        ok &= len(R.BeaconLog(d).recent(day + 3600)) == 5 and not R.BeaconLog(d).recent(day + 200000)
    return ok


def slow(link):
    """The narrow slice for the beacon: a weak carrier 30 Hz above 144.482 MHz comes out there,
    8 times as strong; one 1 kHz away does not."""
    import radiolog as R
    r = R.Radio(link)
    r.open()
    u = _mon.setdefault("slow", fm_channels([(144.48203, 1.0, None), (144.4830, 30, None)], 1.0))
    for i in range(0, len(u) - R.CHUNK, R.CHUNK):
        r.data(u[i:i + R.CHUNK])
        if i // R.CHUNK % 200 == 199:
            r._drain(0)
            r.fetch_audio()
    r._drain(0)
    r.ask(3, 0, r.session)
    r.fetch_audio()
    z = [complex(a, b) for _, p in r.slow[1:] for a, b in zip(p[::2], p[1::2])]
    amp = lambda hz: abs(sum(v * cmath.exp(-2j * math.pi * hz * k / 781.25) for k, v in enumerate(z))) / max(1, len(z))   # noqa: E731
    best = max(range(-300, 301, 2), key=amp) if z else 0
    want = 1.0 / 127.5 * 16384 * 8
    ok = len(z) >= 480 and abs(best - 30) <= 2 and abs(20 * math.log10(amp(30) / want)) < 1.5 and [b for b, _ in r.slow] == list(range(7, 8 * len(r.slow), 8))
    print("Slice for the beacon: %d samples, %+d Hz, %.1f dB from right: %s" % (len(z), best, 20 * math.log10(max(1e-9, amp(30)) / want), "OK" if ok else "WRONG"))
    return ok


class NoText:
    """As much of a Transcriber as its _next() needs."""
    def __init__(self, log):
        import threading
        self.log, self.lock, self.done = log, threading.Lock(), {}


def held(link):
    """The squelch of the picture channels stays open through a fade; the others' closes."""
    import radiolog as R
    r = R.Radio(link)
    r.open()
    u = _mon.setdefault("held", fm_channels([(145.8, 8, None), (145.5, 8, None), (144.5, 8, None), (145.8834, 8, None)], 0.4) + fm_channels([], 1.6))
    got = {}
    for i in range(0, len(u) - R.CHUNK, R.CHUNK):
        r.data(u[i:i + R.CHUNK])
        if i // R.CHUNK % 200 == 199:
            r._drain(0)
            for c, sig, n, _, _ in r.fetch_audio():
                got.setdefault(R.CHANNELS[c][0], []).append((n, sig))
    r._drain(0)
    r.ask(3, 0, r.session)
    for c, sig, n, _, _ in r.fetch_audio():
        got.setdefault(R.CHANNELS[c][0], []).append((n, sig))
    n = {k: len(v) for k, v in got.items()}
    ok = all(n.get(k, 0) > 70 for k in ("ISS-V", "SSTV", "SONATE")) and 20 < n.get("S20", 0) < 45
    for k in ("ISS-V", "SSTV", "SONATE"):                         # none missing, and marked as noise after the signal
        v = got.get(k, [])
        ok &= [b[0] for b in v] == list(range(v[0][0], v[0][0] + len(v))) if v else False
        ok &= not any(b[1] for b in v[25:])
    print("Squelch held open for pictures: %s: %s" % (n, "OK" if ok else "WRONG"))
    return ok


def packets(link):
    """Two packets on 144.800, one with a weak 2200 Hz tone, two on 145.825 with the
    largest Doppler shift of the ISS, one each way, and one on 144.950, beside a voice channel: decoded by
    the packet receivers (core 1 on the board), each reported once."""
    import radiolog as R
    if "pk" not in _mon:
        a, f1 = packet_audio(b"!5300.00N/00700.00W-Core 1 test")
        b, f2 = packet_audio(b">Weak high tone", 0.35)
        gap = [0.0] * 1500
        tone = [math.sin(2 * math.pi * 1000 * k / 12500) for k in range(20000)]
        x = gap + a + gap + b + gap
        c, f3 = packet_audio(b">ISS rising")
        d, f4 = packet_audio(b">ISS setting", 0.7)
        e, f5 = packet_audio(b"Identification")
        _mon["pk"] = [(0, f1), (0, f2), (1, f3), (1, f4), (R.IDENT, f5)], fm_channels(
            [(144.8, 8, x), (145.5, 20, tone), (145.8284, 5, gap + c)], len(x) / 12500.0) + fm_channels(
            [(145.8216, 5, d + gap), (144.95, 5, gap + e + gap), (145.5, 20, tone)], (max(len(d), len(e)) + 3000) / 12500.0)
    want, u = _mon["pk"]
    r = R.Radio(link)
    r.open()
    k0 = dict(r.core1)
    for i in range(0, len(u), R.CHUNK):
        r.data(u[i:i + R.CHUNK])
    r._drain(0)
    r.ask(3, 0, r.session)
    got = []
    for _ in range(20):
        got += r.packets()
    n = r.core1["blocks"] - k0["blocks"]
    ok = sorted((c, f) for f, _, c in got) == sorted(want) and r.core1["lost"] == k0["lost"] and n == 3 * (len(u) // 2 // 96 // 640)
    print("Packets on 144.800: %d of 2, on 145.825 with Doppler: %d of 2, on 144.950: %d of 1; %d blocks, %d lost: %s"
          % (sum(c == 0 for _, _, c in got), sum(c == 1 for _, _, c in got), sum(c == R.IDENT for _, _, c in got), n, r.core1["lost"] - k0["lost"], "OK" if ok else "WRONG"))
    busy = r.core1["busy"] - k0["busy"]
    if busy:
        print("Core 1 busy: %.1f%%" % (busy * 1024 / (n / 3 * 0.0256 * 625e6) * 100))
    return ok


def tones(link):
    """CTCSS on core 3: the tones under voice or another tone on four channels at once (five opening together
    count as overload), and none where there is only a voice with 150 Hz hum. Each goes with its own recording."""
    import tempfile, radiolog as R
    want = {"S20": 77.0, "RV59": 110.9, "RV62": 254.1}
    if "ctcss" not in _mon:
        v, n = speech(), 37500
        w = lambda f: 2 * math.pi * f / 12500
        voice = [0.7 * (v[k % len(v)] if v else math.sin(w(1000) * k)) for k in range(n)]
        low = lambda f, hz, on: [0.7 * on[k] + hz / 2500.0 * math.sin(w(f) * k) for k in range(n)]
        _mon["ctcss"] = fm_channels([(145.5, 12, low(77.0, 600, voice)), (145.7375, 8, low(110.9 * 1.003, 350, voice)),
                                     (145.775, 8, low(254.1, 500, [math.sin(w(1000) * k) for k in range(n)])),
                                     (145.3, 8, low(150.0, 500, voice))], 3) + fm_channels([], 0.8)
    r, u, got = R.Radio(link), _mon["ctcss"], []
    r.open()
    was = dict(r.core3b)
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                for a in r.fetch_audio():
                    lg.add(*a)
                for t in r.tones():
                    got.append(t)
                    lg.tone(*t)
        kept = {R.CHANNELS[c][0]: t.get("ctcss") for c, t in lg.open.items() if t.get("ctcss")}
    got = [(b, c, what / 10.0, m, dev) for b, c, what, m, dev in got]
    heard = {R.CHANNELS[c][0]: hz for _, c, hz, _, _ in got}
    ok = heard == want and len(got) == len(want) and kept == {k: [v] for k, v in want.items()} and r.core3b["lost"] == was["lost"]
    print("CTCSS tones: %s; %d blocks lost: %s" % (", ".join("%s %.1f Hz (measured %.2f, %d Hz deviation, after %.1f s)" % (R.CHANNELS[c][0], hz, m, dev, b * 0.0256) for b, c, hz, m, dev in got),
                                                 r.core3b["lost"] - was["lost"], "OK" if ok else "WRONG"))
    busy = r.core3b["busy"] - was["busy"]
    if busy:
        print("Core 3 busy with it: %.1f%%, four channels open" % (busy * 1024 / (3 * 6.25e6)))
    return ok


def digital(link):
    """Digital voice on core 3: C4FM, both kinds of DMR and D-STAR, made of random symbols between the sync patterns of
    ETSI TS 102 361-1, Yaesu and JARL, are told apart, once each. That a voice is none, tones() shows. Each goes into the list."""
    import tempfile, radiolog as R
    rnd, level = random.Random(21), {"01": 3, "00": 1, "10": -1, "11": -3}
    if "digital" not in _mon:
        some = lambda n: [rnd.choice((-3, -1, 1, 3)) for _ in range(n)]
        two = lambda n: [rnd.choice((-1, 1)) for _ in range(n)]
        sync = lambda h: [level[format(int(h, 16), "0%db" % (4 * len(h)))[i:i + 2]] for i in range(0, 4 * len(h), 2)]
        slot = lambda h: some(60) + sync(h) + some(60)
        gap = [0] * 144

        def wave(s, hz):                                # pulses of the transmitter's root raised cosine filter, 12.5 kS/s
            def pulse(t, b=0.2):
                x = 4 * b * t
                d = math.pi * t * (1 - x * x)
                return 1 - b + 4 * b / math.pi if abs(t) < 1e-9 else (math.sin(math.pi * t * (1 - b)) + x * math.cos(math.pi * t * (1 + b))) / (d or 1e-9)
            tab = [pulse(k / 125.0) for k in range(-750, 751)]          # 48 / 125 symbols a sample
            out = []
            for i in range(17500):
                p = i * 48
                q = p // 125
                out.append(hz / 2500.0 * sum(s[k] * tab[p - 125 * k + 750] for k in range(max(0, q - 5), min(len(s), q + 6))))
            return out
        dstar = [1, -1] * 40 + two(560) + [1 if c == "1" else -1 for c in "101010101011010001101000"] + two(20 * 96 + 72) + [1 if c == "1" else -1 for c in "101010101011010001101000"] + two(4100)
        _mon["digital"] = fm_channels([(145.75, 14, wave(sum((sync("D471C9634D") + some(460) for _ in range(15)), []), 900)),
                                       (145.6, 10, wave(sum((slot("755FD7DF75F7") + some(144) for _ in range(25)), []), 648)),
                                       (145.5, 10, wave(sum((slot("D5D7F77FD757") + gap for _ in range(25)), []), 648)),
                                       (145.2875, 12, wave(dstar, 1200))], 1.4) + fm_channels([], 0.8)
    r, u, got, want = R.Radio(link), _mon["digital"], {}, {"RV60": ["C4FM (Fusion)"], "RV48": ["DMR, repeater"], "S20": ["DMR"], "V23": ["D-STAR"]}
    r.open()
    was = dict(r.core3b)
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                r.fetch_audio()
                for t in r.tones():
                    lg.tone(*t)
        for e in R.Log(d).digital.newest():
            got.setdefault(e["channel"], []).append(e["mode"])
        lg.finish()
    lost, busy = r.core3b["lost"] - was["lost"], r.core3b["busy"] - was["busy"]
    ok = got == want and not lost
    print("Digital voice: %s; %d blocks lost%s: %s" % (", ".join("%s %s" % (c, " and ".join(m)) for c, m in sorted(got.items())) or "none", lost,
                                                      "; core 3 busy %.1f%%, four channels open" % (busy * 1024 / (1.4 * 6.25e6)) if busy else "", "OK" if ok else "WRONG"))
    return ok


def golay(code):
    """The 23 bits of a DCS code, first bit sent first: nine of the code, 100, eleven of the Golay code
    x^11 + x^10 + x^6 + x^5 + x^4 + x^2 + 1. The published word of 023 is 763813 hexadecimal."""
    r = (0x800 | code) << 11
    for i in range(22, 10, -1):
        r ^= (0xC75 << i - 11) * (r >> i & 1)
    return [(r << 12 | 0x800 | code) >> i & 1 for i in range(23)]


def calls(link):
    """Core 3: DCS under a voice, DTMF and the 1750 Hz tone, once each and nothing from the voice alone. They go into the list and to
    the recording; a carrier 400 Hz off is measured. Digits too close together or too few are speech."""
    import tempfile, calls as C, radiolog as R
    if "calls" not in _mon:
        v, w, word = speech(), lambda f: 2 * math.pi * f / 12500, golay(0o754)
        voice = [0.6 * (v[k % len(v)] if v else math.sin(w(1000) * k)) for k in range(28000)]
        low = lambda k: sum(word[int((k + j) * 134.4 / 12500) % 23] - 0.5 for j in range(-20, 21)) / 41 * 2
        keys = [(0, 0)] * 2500
        for a, b in ((697, 1209), (770, 1336), (852, 1477), (941, 1633)):       # 1, 5, 9, D
            keys += [(a, b)] * 800 + [(0, 0)] * 800
        keys += [(0, 0)] * 2500 + [(1750, 0)] * 5000
        _mon["calls"] = fm_channels([(145.5, 12, [400 / 2500.0 + 0.2 * low(k + 40) + voice[k] for k in range(28000)]),
                                     (145.2125, 12, [sum(0.45 * math.sin(w(f) * k) for f in p if f) for k, p in enumerate(keys)]),
                                     (145.7375, 8, voice)], 2.24) + fm_channels([], 0.8)
    r, u = R.Radio(link), _mon["calls"]
    r.open()
    was, got = dict(r.core3b), {}
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                for a in r.fetch_audio():
                    lg.add(*a)
                for t in r.tones():
                    lg.tone(*t)
        lg.finish()
        for e in R.Log(d).digital.newest():
            got.setdefault(e["channel"], []).insert(0, e["mode"])
        off = {e["channel"]: e["hz"] for e in lg.prints.newest()}
        kept = {e["channel"]: e.get("dcs") for e in lg.entries if e.get("dcs")}
        guest = [e["mode"] for e in lg.digital.shown(True)]
    lost, busy = r.core3b["lost"] - was["lost"], r.core3b["busy"] - was["busy"]
    ok = got == {"S20": ["DCS 754"], "V17": ["DTMF 159D", "1750 Hz tone"]} and sorted(guest) == ["1750 Hz tone", "DCS 754"] and not lost
    # The word has more ones than zeros, or fewer: that shifts the middle of the carrier.
    ok &= kept in ({}, {"S20": ["754"]}) and abs(off["S20"] - off["RV59"] - 400 - 500 * (2 * sum(golay(0o754)) / 23.0 - 1)) < 20 and golay(0o23) == [0x763813 >> i & 1 for i in range(23)]
    ok &= C.dialled([(0, "1"), (10, "2"), (12, "3"), (20, "4"), (200, "5"), (210, "6")]) == ["124"] and C.dialled([(0, "9"), (7, "9"), (9, "6")]) == []
    print("Calls: %s; carriers %s Hz; %d blocks lost%s: %s" % (", ".join("%s %s" % (c, " and ".join(m)) for c, m in sorted(got.items())) or "none", ", ".join("%s %+.0f" % x for x in sorted(off.items())), lost,
                                                              "; core 3 busy %.1f%%, three channels open" % (busy * 1024 / (2.24 * 6.25e6)) if busy else "", "OK" if ok else "WRONG"))
    return ok


def offset(link):
    """Step 0, where the dongle has an offset of its own: that alone must not open the input of RV52, a signal must, and its carrier is
    measured. So must the other inputs of repeaters."""
    import tempfile, radiolog as R
    tone = lambda hz, n: [hz / 2500.0 + 0.5 * math.sin(2 * math.pi * 1000 * k / 12500) for k in range(n)]
    if "offset" not in _mon:
        add = lambda u: bytes(min(255, b + 3 + (i & 1)) for i, b in enumerate(u))
        _mon["offset"] = add(fm_channels([], 1.0) + fm_channels([(145.05, 9, tone(300, 12500)), (145.1, 9, tone(-200, 12500)), (145.15, 9, tone(0, 12500)), (145.0, 9, tone(100, 12500))], 1.0) + fm_channels([], 0.6))
    r, u, open_ = R.Radio(link), _mon["offset"], []
    r.open()
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                for a in r.fetch_audio():
                    open_ += [(R.CHANNELS[a[0]][0], a[2])] * (a[0] != R.SSB and bool(a[1]))
                    lg.add(*a)
        lg.finish()
        hz = {e["channel"]: e["hz"] for e in lg.prints.newest()}
        kept = {e["channel"]: e["seconds"] for e in lg.entries}             # a tone alone, which goes elsewhere, see monitor()
        lg.open[R.BINS.index(R.bin_of(145.05))] = {"start": 1.8e9, "blocks": [(1, array.array("h", [1500 + (i & 1) for i in range(R.AUDIO)]))] * 60, "power": 1e6}      # a bare carrier
        lg.finish()
        bare = [e["seconds"] for e in lg.entries][-1:]
    first = min([b for _, b in open_] or [0]) * R.BLOCK_S
    ok = {c for c, _ in open_} == {"RV48-IN", "RV52-IN", "RV56-IN", "RV60-IN"} and 0.9 < first < 1.1 and set(hz) == {c for c, _ in open_}
    ok = ok and all(abs(hz[c] - w) < 25 for c, w in (("RV48-IN", 100), ("RV52-IN", 300), ("RV56-IN", -200), ("RV60-IN", 0)))
    ok = ok and set(kept) == set(hz) and all(0.9 < v < 1.2 for v in kept.values()) and bare == [1.5]
    print("Inputs of repeaters beside the dongle's offset: %s, from %.2f s: %s" % (", ".join("%s %+d Hz" % x for x in sorted(hz.items())) or "none", first, "OK" if ok else "WRONG"))
    return ok


def keyups(link):
    """The start of a transmission, from the block before the squelch opens: three transmitters whose amplitude rises, and whose frequency
    settles, in a known way, at different places in a block. They must be found again in the log, and the frequency within 60 Hz."""
    import tempfile, radiolog as R
    # MHz, at (s), linear rise (ms), Hz off at first, ms to settle to 1/e of it
    want = {"S20": (0.5, 1.0, 900, 4.0), "V17": (0.6085, 4.0, -700, 9.0), "RV62": (0.731, 8.0, 0, 1.0)}
    mhz = {c[0]: c[1] for c in R.CHANNELS}
    if "keyup" not in _mon:
        made = []
        for name, (at, rise, off, tau) in want.items():
            x, ph = [], 0.0
            for k in range(20000):
                ms = (k / 12500 - at) * 1000
                ph += 2 * math.pi * (off * math.exp(-max(0, ms) / tau)) / 12500
                a = min(1, max(0, ms / rise))
                x.append(complex(a * math.cos(ph), a * math.sin(ph)))
            made.append((mhz[name], 14, x))
        _mon["keyup"] = fm_channels(made, 1.6)
    r, u, bad = R.Radio(link), _mon["keyup"], []
    r.open()
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                for v in r.keyups():                    # live they can come before the audio of their block
                    lg.keyup(*v)
                for a in r.fetch_audio():
                    lg.add(*a)
        r._drain(0)
        r.ask(3, 0, r.session)
        for a in r.fetch_audio():
            lg.add(*a)
        for v in r.keyups():
            lg.keyup(*v)
        lg.finish()
        got = {e["channel"]: e["key"] for e in lg.prints.newest(100) if e["key"]}
        kept = {x["channel"]: len(x["iq"]) for x in lg.known.rows("SELECT * FROM starts")}
    for name, (at, rise, off, tau) in want.items():
        k = got.get(name)
        if not k or kept.get(name) != 6 * 1284:
            bad.append(name + " missing")
            continue
        # From 10 to 90% is 0.8 of the rise, longer by the filter of the channel and the smoothing.
        if not 0.8 * rise - 0.3 < k["rise"] < 0.8 * rise + 0.6:
            bad.append("%s rises in %s ms" % (name, k["rise"]))
        worst = max(abs(f - off * math.exp(-(rise / 2 + (s - 15) * 0.4) / tau)) for s, f in enumerate(k["freq"]) if s >= 15 + 2)
        if worst > 60 or max(k["level"][:3]) > -20 or min(k["level"][50:]) < -1:
            bad.append("%s: %.0f Hz wrong, level %s" % (name, worst, k["level"]))
    print("Starts of transmissions: %s: %s" % (", ".join("%s rises in %s ms" % (n, k["rise"]) for n, k in sorted(got.items())), "WRONG: " + ", ".join(bad) if bad else "OK"))
    return not bad


def weak(link):
    """Carriers on the inputs of repeaters, far too weak for the squelch: each is noted once, with its frequency, strength and length; not the
    dongle's own offset on RV52-IN, nor one that was there from the start."""
    import tempfile, radiolog as R
    mhz = {c[0]: c[1] for c in R.CHANNELS}
    cn = lambda db: math.sqrt(2 * (25 + 1 / 12) * 12500 / R.RATE * 10 ** (db / 10.0))      # amplitude for dB over the noise in 12.5 kHz
    want = {"RV54-IN": (0.4, 1.9, 210, -14), "RV62-IN": (0.9, 1.7, -640, -10)}              # from, to (s), Hz, dB
    if "weak" not in _mon:
        made = [(mhz["RV60-IN"], cn(-8), None)]            # 100 kHz off the centre, 24 samples: fits the pieces below
        for name, (a, b, hz, db) in want.items():
            made.append((mhz[name] + hz * 1e-6, cn(db), [complex(a <= k / 12500 < b) for k in range(30000)]))
        steady, rnd = fm_channels(made[:1], 0.6), random.Random(3)
        calm = b"".join(steady[k:k + 1344] for k in (48 * rnd.randrange(0, 29000) for _ in range(int(8 * R.RATE) // 672)))
        _mon["weak"] = calm + fm_channels(made, 2.4) + calm[:1344 * 18000]
    r, u, bad = R.Radio(link), _mon["weak"], []
    r.open()
    with tempfile.TemporaryDirectory() as d:
        log, missed, last = R.WeakLog(d), 0, {}
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 200 == 0:
                r._drain(r.WINDOW)
                r.fetch_audio()
                for c, n, spec in r.spectra():
                    missed += c in last and n - last[c] != 16
                    last[c] = n
                    log.add(c, n, spec, [], 0, 1.8e9 + n * R.BLOCK_S)
                log.tick(["RV62"] if 9.6 < r.seq * 672 / R.RATE < 10.4 else [], 1.8e9 + r.seq * 672 / R.RATE)
        got = log.list
    if len(last) != 8 or missed:
        bad.append("%d channels, %d spectra missed" % (len(last), missed))
    for name, (a, b, hz, db) in want.items():
        e = [e for e in got if e["channel"] == name]
        full = db + 10 * math.log10(2 * (25 + 1 / 12) * 12500 / R.RATE / 127.5 ** 2)
        if len(e) != 1 or abs(e[0]["hz"] - hz) > 4 or abs(e[0]["seconds"] - (b - a)) > 0.85 or abs(e[0]["db"] - full) > 2.5 or e[0]["output"] != (name == "RV62-IN") or e[0]["open"]:
            bad.append("%s should be %.1f s, %d Hz, %.1f dB: %s" % (name, b - a, hz, full, e))
    if len(got) != 2:
        bad.append("%d in all: %s" % (len(got), got))
    print("Weak carriers on repeater inputs: %s: %s" % (", ".join("%s %+d Hz, %.1f dB, %.1f s" % (e["channel"], e["hz"], e["db"], e["seconds"]) for e in got), "WRONG: " + "; ".join(bad) if bad else "OK"))
    return not bad


def matched():
    """Which transmissions are taken for the same transmitter as a marked interference, and for the same station. A bare carrier shows how it
    settles; under speech or music that cannot be seen (real ones, 2026-12-26: RV54 111.00 Hz four times, carrier within 11 Hz, starts all different)."""
    import json, tempfile, calls as C, interference as I, radiolog as R
    rnd, bad = random.Random(5), []
    curve = lambda a, t, late=0: [round(a * math.exp(-max(0, k - late) / t) + rnd.gauss(0, 8)) for k in range(30)]
    talk = lambda: [round(rnd.gauss(0, 200)) for _ in range(30)]
    def p(when, channel, hz, start, tone=None):
        return {"time": "2026-12-29 " + when, "channel": channel, "seconds": 8.0, "db": -40.0, "hz": hz, "rms": 500, "start": start, "tone": tone}
    a, b = p("20:05:00", "RV54-IN", 420, curve(-600, 8), [88.65, 600]), p("20:06:00", "V17", -75, talk(), [77.0, 600])
    list_ = [(a, None, 1, True), (b, None, 2, True),
             (p("20:20:00", "RV52-IN", 455, curve(-600, 8, 3), [103.5, 610]), ["start"], 1, True),      # another repeater, another tone, squelch later
             (p("20:21:00", "V17", 390, curve(-600, 8)), ["start"], 1, True), (p("21:40:00", "V17", 440, talk(), [88.66, 500]), ["tone"], 1, True),
             (p("21:41:00", "S20", 440, talk()), [], 1, False), (p("21:42:00", "S20", 425, talk(), [88.5, 600]), None, 3, True),       # its tone is right
             (p("21:43:00", "S20", 420, curve(500, 8)), None, 3, False), (p("21:44:00", "S20", -300, curve(-600, 8)), None, 4, True),
             (p("21:45:00", "S20", -70, talk(), [77.0, 600]), None, 2, False),                          # 77.0 as it should be: many have that
             (p("21:46:00", "S20", 430, talk()), [], None, False), (p("21:47:00", "RV54", 420, curve(-600, 8), [88.65, 600]), None, None, None)]
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "prints.jsonl"), "w") as f:       # from before there was a database
            f.writelines(json.dumps(dict(e, time=e["time"].replace("2026-12-29", time.strftime("%Y-%m-%d")))) + "\n" for e in (a, list_[-1][0]))
        lg = R.Log(d)
        if [(s["n"], s["count"], s["channels"]) for s in lg.known.shown()] != [(1, 1, ["RV54-IN"])]:
            bad.append("first")
    with tempfile.TemporaryDirectory() as d:
        k = I.Stations(d)
        for e, _, n, sure in list_[:-1]:
            if k.add(e) != (n, sure) or k.add(e) != (n, sure):      # twice: counted once
                bad.append("station " + e["time"][11:])
        if any(s["like"] or s["marked"] for s in k.shown()) or k.mark("x", "V17", True) is None or k.mark("2026-12-29 21:47:00", "RV54", True) is None or k.mark(a["time"], a["channel"], True):
            bad.append("mark")
        k.heard("2026-12-29 20:21:00", "V17", ["EI0TST", "GW4XYZ"]), k.heard("2026-12-29 21:40:00", "V17", ["GW4XYZ", "M0AAA"]), k.heard("2026-12-29 21:40:00", "V17", ["GW4XYZ"])
        bad += ["name"] * ([k.name(1, "gw4-xyz"), k.name(1, "<b>") is None, k.name(99, "EI0TST") is None, k.name(2, "EI0TST"), k.name(2, None)] != [None, False, False, None, None])
        k = I.Stations(d)                                   # it is in the file
        got = {(e["time"], e["channel"]): e for n in (1, 2, 3, 4, None) for e in k.transmissions(n, [{"id": "a", "time": a["time"], "channel": a["channel"]}])}
        bad += ["match " + e["time"][11:] for e, why, _, _ in list_[:-1] if (got[e["time"], e["channel"]]["like"] or {}).get("why") != why]
        s = {s["n"]: s for s in k.shown()}
        if (len(got), [(n, s[n]["count"], s[n]["unsure"], s[n]["marked"], s[n]["like"]) for n in (1, 2, 3, 4, None)]) != (11, [(1, 5, 1, 1, 3), (2, 2, 1, 0, 0), (3, 2, 1, 0, 0), (4, 1, 0, 0, 0), (None, 1, 1, 0, 0)]):
            bad.append("counts %s" % s)
        if s[1]["call"] != "GW4XYZ" or s[1]["calls"] != [["GW4XYZ", 2], ["EI0TST", 1]] or s[2]["call"] or s[1]["channels"] != ["RV52-IN", "RV54-IN", "S20", "V17"] or got[a["time"], a["channel"]]["id"] != "a":
            bad.append("list")
        if k.forget(1) is None or k.forget(4) or 4 in {s["n"] for s in k.shown()}:
            bad.append("forget")
        # One that drifts by 25 Hz every 10 minutes stays one, but not after a long pause, nor with another tone, nor by a jump.
        dr = [dict(p("%02d:%02d:00" % (8 + i // 6, i % 6 * 10), "S22", 5000 + 25 * i, talk(), [95.0, 600]), time="2026-12-28 %02d:%02d:00" % (8 + i // 6, i % 6 * 10)) for i in range(13)]
        n = k.add(dr[0])[0]
        if [k.add(e) for e in dr[1:]] != [(n, True)] * 12 or k.add(dict(dr[0], time="2026-12-28 10:05:00", hz=5290, tone=None)) != (n, False) or k.add(dict(dr[0], time="2026-12-28 10:06:00", hz=5300, tone=[94.6, 600]))[0] == n \
                or k.add(dict(dr[0], time="2026-12-28 10:07:00", hz=5420))[0] == n or k.add(dict(dr[0], time="2026-12-28 13:30:00", hz=5250, tone=[95.0, 600]))[0] == n or k.add(dict(dr[0], time="2026-12-28 13:31:00", hz=5010)) != (n, True):
            bad.append("drift")
        # Of two with the same carrier, the one that comes on alike.
        def key(rise, turn, snr=25):
            return {"rise": 1.0, "snr": snr, "level": [round(max(-30, min(0, (i - 15) * 6 / rise - 6)) + rnd.gauss(0, 0.2), 1) for i in range(90)], "freq": [None] * 15 + [round(turn * math.exp(-i / 10) + rnd.gauss(0, 60)) for i in range(75)]}
        one, two = (k.add(dict(p("0%d:00:00" % h, "S22", hz, talk()), key=key(*v))) for h, hz, v in ((1, 8000, (1, 0)), (2, 8080, (6, 900))))
        if one[0] == two[0] or [k.add(dict(p("03:%s:00" % m, "S22", 8040, talk()), key=v)) for m, v in (("00", key(1, 0)), ("01", key(6, 900)), ("02", key(3, -900)), ("03", None))] != [(one[0], False), (two[0], False), (None, False), (None, False)]:
            bad.append("comes on alike")
        old = dict(b, time="2026-09-01 10:00:00", hz=3000)          # its transmissions go, it and its count stay
        n = k.add(old)[0]
        k.day = ""
        k.add(dict(b, time="2026-09-01 10:01:00", hz=-3000))
        if k.transmissions(n, []) or [s["count"] for s in k.shown() if s["n"] == n] != [1] or not k.has(a):
            bad.append("90 days")
        lg = R.Log(d)
        for x in ("a", "b"):                                # the recording of the marked one outlives the others
            open(os.path.join(d, x + ".wav"), "w").close()
        lg.entries = [{"id": "a", "time": a["time"], "channel": a["channel"], "file": "a.wav"}, {"id": "b", "time": a["time"], "channel": "V17", "file": "b.wav"}]
        with open(lg.path, "w") as f:
            f.writelines(json.dumps(e) + "\n" for e in lg.entries)
        if lg.remove(lambda e: True) != 1 or [e["id"] for e in lg.entries] != ["a"] or os.listdir(d).count("a.wav") != 1:
            bad.append("kept")
        lg.known.mark(a["time"], a["channel"], False)
        if any(s["like"] or s["marked"] for s in lg.known.shown()):
            bad.append("taken away")
    # The quiet part between two words: a hum of 100 Hz with 30 Hz of deviation and some noise.
    x = [300 + (30 * math.sin(2 * math.pi * 100 * i / 12500) + rnd.gauss(0, 3) + (900 * math.sin(i / 5.0) if not 8000 < i < 24000 else 0)) / C.HZ for i in range(32000)]
    f = C.fingerprint([(1, [int(v) for v in x[i:i + 320]]) for i in range(0, 32000, 320)], 0)
    top = max(range(len(f["spectrum"])), key=lambda i: f["spectrum"][i])
    if not 19 < f["quiet"] < 24 or not C.EDGES[top] <= 8.2 < C.EDGES[top + 1] or abs(10 * math.log10(sum(10 ** (v / 10) for v in f["spectrum"][top - 1:top + 2])) - 26.5) > 1 or f["spectrum"][-1] > 10:
        bad.append("spectrum %s" % f)
    print("Stations and marked interference: %s" % ("WRONG: " + ", ".join(bad) if bad else "OK"))
    return not bad


def voice_like(x):
    """How much SSB audio is like the voice sent, 1 at best."""
    v = _mon["v"][5000:15000]
    # Only the part of the voice inside 300-2700 Hz can come back.
    h = [a / 2.0 ** 19 * math.cos(2 * math.pi * 1500 * (k - 63) / 12500)
         for k, a in enumerate(B.lowpass(127, 2 * 1200 / 12500.0, 1 << 20))]
    # The carrier phase is unknown, so compare with the voice and with its
    # 90-degree shifted copy.
    if "band" not in _mon:
        z = sideband(_mon["v"])
        _mon["band"] = [[sum(a * b for a, b in zip(h, y[4937:15064][i:i + 127])) for i in range(len(v))]
                        for y in ([q.real for q in z], [q.imag for q in z])]
    c = lambda a, b: sum(p * q for p, q in zip(a, b))
    best = 0
    for s in range(4960, 5100):
        y = x[s:s + len(v)]
        best = max(best, math.sqrt(sum(c(w, y) ** 2 / c(w, w) for w in _mon["band"]) / (c(y, y) or 1)))
    return best


def net(link):
    """The net on 144.330, 5 kHz above its step: the voice, no lower sideband, and RV62,
    whose mirror image falls there, still opens."""
    import radiolog as R
    ok = [R.net_on(time.mktime((2026, 12, 25, h, m, 0, 0, 0, -1))) for h, m in ((19, 54), (19, 55), (21, 9), (21, 10))] == [False, True, True, False]
    if "net" not in _mon:
        v, tone = _mon["v"], [math.sin(2 * math.pi * 1000 * k / 12500) for k in range(27500)]
        _mon["net"] = [fm_channels([(144.33, 6, sideband(v or tone))], 2.2) + _mon["pad"], fm_channels([(144.329, 20, None)], 0.4) + _mon["pad"],
                       fm_channels([(145.775, 14, tone), (144.325, 5, [-x for x in tone])], 1)]
    r, out = R.Radio(link, True), []
    for u in _mon["net"]:
        r.open()
        out.append([])
        for i in range(0, len(u), R.CHUNK):
            r.data(u[i:i + R.CHUNK])
            if r.seq % 128 == 0:
                r._drain(r.WINDOW)
                out[-1] += r.fetch_audio()
        r._drain(0)
        r.ask(3, 0, r.session)
        out[-1] += r.fetch_audio()
    like = voice_like([s * 2.0 ** R.tuning(g[1])[0] for g in out[0] if g[0] == R.SSB for s in g[4]]) if _mon["voice"] else 1
    g = [b for b in out[1] if b[0] == R.SSB and b[2] == 10][0]
    rej = 10 * math.log10(g[3] / max(1e-9, 16 * sum((v * 2.0 ** (R.tuning(g[1])[0] - 14)) ** 2 for v in g[4]) / len(g[4])))
    rv62 = sum(R.CHANNELS[b[0]][0] == "RV62" for b in out[2] if b[0] < len(R.CHANNELS))
    ok = ok and like > 0.9 and rej > 30 and rv62 > 30
    print("Net on 144.330: %.3f like the original, lower sideband rejected by %.0f dB, RV62 open for %d blocks: %s" % (like, rej, rv62, "OK" if ok else "WRONG"))
    return ok


def monitor(link):
    """All channels at once: known signals in, the right recordings out."""
    import tempfile, wave, radiolog as R
    if "u" not in _mon:
        v = speech()
        if v is None:
            print("No Windows voice: the speech part of the test is NOT run")
        tone = [math.sin(2 * math.pi * 1000 * k / 12500) for k in range(27500)]
        _mon["voice"] = v is not None
        _mon["u"] = fm_channels([(145.5, 12, v or tone), (145.6125, 12, keyed()), (145.25, 6, tone),
                                 (145.775, 8, None), (144.95, 50, tone),
                                 # a strong signal and its mirror image on S13, which must stay shut
                                 (144.775, 14, tone), (145.325, 5, [-x for x in tone]),
                                 (145.4125, 8, tone),           # between S16 and S17: neither may open
                                 (144.3, 6, sideband(v or tone))], 2.2)
        _mon["v"] = v
        # SSB comes 6.2 s later than the rest: noise until then.
        calm, rnd = fm_channels([], 0.3), random.Random(9)
        _mon["pad"] = b"".join(calm[k:k + 1344] for k in (2 * rnd.randrange(len(calm) // 2 - 672) for _ in range(int(6.5 * R.RATE) // 672)))
        _mon["u"] += _mon["pad"]
    r = R.Radio(link)
    r.open()
    k0 = r.status.kcycles
    got = []
    u = _mon["u"]
    for i in range(0, len(u), R.CHUNK):
        r.data(u[i:i + R.CHUNK])
        if r.seq % 128 == 0:
            r._drain(r.WINDOW)
            got += r.fetch_audio()
    r._drain(0)
    r.ask(3, 0, r.session)
    got += r.fetch_audio()
    hash1, busy = r.status.h_audio, r.status.kcycles - k0
    # A carrier 1 kHz below 144.300 is in the lower sideband: it must be rejected.
    u2 = _mon.setdefault("low", fm_channels([(144.299, 20, None), (145.2125, 12, None), (145.625, 12, None), (145.7375, 12, None)], 0.4) + _mon["pad"])
    r.open()
    low = []
    for i in range(0, len(u2), R.CHUNK):
        r.data(u2[i:i + R.CHUNK])
        if r.seq % 128 == 0:
            r._drain(r.WINDOW)
            low += r.fetch_audio()
    r._drain(0)
    r.ask(3, 0, r.session)
    low += r.fetch_audio()
    steady = sorted((i + 96) % 192 - 96 for i, b in enumerate(r.band()) if b[2] >= 10)
    g = [b for b in low if b[0] == R.SSB and b[2] == 10][0]        # while the carrier was there
    rej = 10 * math.log10(g[3] / max(1e-9, 16 * sum((v * 2.0 ** (R.tuning(g[1])[0] - 14)) ** 2 for v in g[4]) / len(g[4])))
    print("Lower sideband rejected by %.0f dB: %s" % (rej, "OK" if rej > 30 else "WRONG"))
    names = [c[0] for c in R.CHANNELS]
    heard = sorted({names[g[0]] for g in got if g[0] < len(names)})
    ok = heard == ["RV49", "RV62", "S10", "S20", "SSB"] and r.missed == 0
    print("Channels heard: %s: %s" % (" ".join(heard), "OK" if ok else "WRONG"))
    # Signals on V17, RV50 and RV59 must open these and not the channels 12.5 kHz beside them.
    near = sorted({names[b[0]] for b in low if b[0] != R.SSB})
    ok = ok and near == ["RV50", "RV59", "V17"]
    print("Signals on V17, RV50 and RV59 heard on: %s: %s" % (" ".join(near), "OK" if near == ["RV50", "RV59", "V17"] else "WRONG"))
    seen = steady == [R.bin_of(144.3), R.bin_of(145.2125), R.bin_of(145.625), R.bin_of(145.7375)]
    ok = ok and seen
    print("Active frequencies: %s: %s" % (" ".join("%.4f" % (R.CENTRE + b * R.STEP) for b in steady), "OK" if seen else "WRONG"))
    # The 1 kHz tone on S10: 2.5 kHz deviation must come out at 2 * 65536 * 2.5 / 25.
    x = [s for g in got if names[g[0]:g[0] + 1] == ["S10"] for s in g[4]][1250:21250]
    w = [2 * math.pi * 1000 * k / 12500 for k in range(len(x))]
    amp = 2 * abs(complex(sum(a * math.cos(b) for a, b in zip(x, w)), sum(a * math.sin(b) for a, b in zip(x, w)))) / max(1, len(x))
    res = sum(a * a for a in x) / max(1, len(x)) - amp * amp / 2
    snr = 10 * math.log10(amp * amp / 2 / max(res, 1e-9)) if amp else 0
    good = abs(amp / 13107 - 1) < 0.03 and snr > 20
    print("1 kHz tone: level %.3f of expected, %.1f dB above the rest: %s" % (amp / 13107, snr, "OK" if good else "WRONG"))
    if _mon["voice"]:
        x = [s * 2.0 ** R.tuning(g[1])[0] for g in got if g[0] == R.SSB for s in g[4]]
        best = voice_like(x)
        good &= best > 0.9
        print("Upper sideband voice: %.3f like the original: %s" % (best, "OK" if best > 0.9 else "WRONG"))
    with tempfile.TemporaryDirectory() as d:
        lg = R.Log(d)
        for g in got:
            lg.add(*g)
        lg.finish()
        saved = [e["channel"] for e in lg.entries]
        want = ["S20", "SSB"] if _mon["voice"] else []
        rec = sorted(saved) == want and lg.counts["cw"] == 2 and lg.counts["empty"] == 1
        print("Recorded: %s; dropped: %d tone or CW only, %d without audio: %s"
              % (saved, lg.counts["cw"], lg.counts["empty"], "OK" if rec else "WRONG"))
    same = _mon.setdefault("hash", hash1) == hash1
    if busy:
        load = busy * 1024 / (len(u) / 2.0)
        print("DSP busy: %.0f cycles per sample; 260 are available at 2.4 MS/s: %s" % (load, "OK" if load < 200 else "TOO SLOW"))
        good = good and load < 200
    print("Audio hash %08x%s" % (hash1, "" if same else ": DIFFERS from the first run"))
    return ok and good and rec and same and rej > 30
