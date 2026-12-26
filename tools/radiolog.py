"""Records FM and SSB voice from many 2 m channels at once: RTL-SDR dongle -> DSP board
(filters, squelch, FM) -> this PC (drops CW identification, writes WAV files).

  py -3.13 tools/radiolog.py [--gain 36] [--seconds 0]

The web page (web/server.py) starts and shows the same thing. Files go to
%LOCALAPPDATA%\\C6472-radio, or the folder in RADIO_LOG. Standard library only.
"""
import argparse, array, collections, json, math, os, queue, re, shutil, struct
import subprocess, sys, threading, time, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adsb, aircraft, aprsis, beacon, calls, dsplink as L, interference, jt65, mentions, meteor, oscarwatch, packetmap, sstv, weak, wspr, wsprnet
import pskreporter as P
import training
from isspass import place

CENTRE, STEP, RATE = 145.05, 0.0125, 2400000      # MHz, MHz, S/s
STEPS = 192                                         # RATE / STEP, as MON_M in monitor_tables.h
CHUNK = 1344                                        # bytes: 672 samples, a multiple of 96
FS, AUDIO, BLOCK_S = 12500, 320, 0.0256
FOLDER = os.environ.get("RADIO_LOG") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "C6472-radio")
USB, FM, PACKET, MODE_FT8, MODE_CW, MODE_QPSK, PICTURE, BETWEEN, MODE_BEACON, USB_UP, MODE_MSK, INPUT = 1, 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11   # modes in src/monitor.h
CHANNELS = [("SSB", 144.300, "SSB calling, upper sideband"), ("SSTV", 144.5, "SSTV pictures, calling frequency of IARU Region 1"),
            ("S-EMG", 144.525, "Local emergency simplex")]
CHANNELS += [("S%d" % (8 + i), round(145.2 + i * 0.025, 3),
              "Calling channel" if i == 12 else "Simplex") for i in range(16)]
CHANNELS.insert(4, ("V17", 145.2125, "EI2MOG Dundalk Amateur Radio Society"))        # between S8 and S9: busy here
CHANNELS.insert(8, ("V23", 145.2875, "EI2AIR Dunshaughlin, EchoLink"))
# Repeater outputs: all on each frequency in the list of irts.ie, 28/11/2026. The link of EI2TKR and EI2SBR: from the user.
CHANNELS += [("RV48", 145.6, "EI2TRR Three Rock / EI2TGR Kiltimagh / GB3LY Limavady"), ("RV49", 145.6125, "EI2CYR Castleblaney"),
             ("RV50", 145.625, "EI2KMR Killeenadeema"),
             ("RV52", 145.65, "EI2DBR Devil's Bit"), ("RV54", 145.675, "EI2CCR Clermont Cairn / EI2HHR Helvick Head"),
             ("RV56", 145.7, "EI2TKR Truskmore, linked to EI2SBR / EI2MLR Co. Kilkenny"),
             ("RV58", 145.725, "EI2REG Ardagh / GB3NI Belfast"), ("RV59", 145.7375, "GB3CP Fermanagh"),
             ("RV60", 145.75, "EI2MGR Mullaghanish / EI2JPG Barnesmore Gap (C4FM)"), ("RV61", 145.7625, "EI2KPR Kippure"),
             ("RV62", 145.775, "EI2SBR Sliabh Bán, Shannon Basin Radio Club, linked to EI2TKR / GB3WT Omagh"),
             ("ISS-V", 145.8, "Voice and pictures (SSTV) from the International Space Station"),
             ("SONATE", 145.88, "Pictures (SSTV) from the satellite SONATE-2, Würzburg"), ("CSS", 145.985, "Voice and pictures (SSTV) from the Chinese Space Station")]
# Repeater inputs, by the user's choice (2026-12-26): who is heard here is the station itself, see interference.py. First the south.
CHANNELS += [("RV52-IN", 145.05, "Input of EI2DBR Devil's Bit"), ("RV54-IN", 145.075, "Input of EI2HHR Helvick Head / EI2CCR Clermont Cairn"),
             ("RV56-IN", 145.1, "Input of EI2MLR Co. Kilkenny / EI2TKR Truskmore"), ("RV58-IN", 145.125, "Input of EI2REG Ardagh / GB3NI Belfast"),
             ("RV60-IN", 145.15, "Input of EI2MGR Mullaghanish / EI2JPG Barnesmore Gap"), ("RV48-IN", 145.0, "Input of EI2TRR Three Rock / EI2TGR Kiltimagh / GB3LY Limavady"),
             ("RV61-IN", 145.1625, "Input of EI2KPR Kippure"), ("RV62-IN", 145.175, "Input of EI2SBR Sliabh Bán / GB3WT Omagh")]
INPUTS = {c[0] for c in CHANNELS if c[0].endswith("-IN")}           # all their sound is kept, words or not
SSB = 0                                             # index of the one USB channel
NET = ("NET", 144.33, "South Dublin Radio Club net, nightly 20:00 to 21:00, upper sideband")       # in place of 144.300 then: core 4 can tune one
NET_HOURS = "19:55", "21:10"                        # local time
PICTURES = {i for i, c in enumerate(CHANNELS) if c[0] in ("SSTV", "ISS-V", "SONATE", "CSS")}     # their squelch stays open for 30 s, and pictures are looked for
SSB_LATE = 243                                      # blocks: core 4 looks ahead to tune it (SB_AFTER in src/rxlink.h)


def tuning(sig):
    """What comes with a block of USB audio: (shift of the samples, Hz off the channel, sure)."""
    return sig & 31, ((sig >> 8) - 104) * 10, bool(sig & 128)




def net_on(now=None):
    return NET_HOURS[0] <= time.strftime("%H:%M", time.localtime(now)) < NET_HOURS[1]


def bin_of(mhz):
    return int(round((mhz - CENTRE) / STEP))


BINS = [bin_of(c[1]) for c in CHANNELS]
# Mirrors of each other (see Slip): S12 and APRS, S23 and S-EMG, ISS-V and SSB, SSTV and RV48. No CENTRE avoids all; is_leak() in monitor.c helps.
APRS = ("APRS", 144.8, "1200 baud packet, decoded on DSP core 1")
FT8 = ("FT8", 144.174, "FT8, decoded on DSP core 2")
CW = ("CW", 144.05, "CW calling, Morse decoded on DSP core 3")
MSK = ("MSK144", 144.36, "MSK144 by meteor scatter, decoded on DSP core 3")
WSPR = ("WSPR", 144.4905, "WSPR, weak signals over 2 minutes, decoded on DSP core 5")
DIGITAL = {1: "DMR, repeater", 2: "DMR", 3: "C4FM (Fusion)", 4: "D-STAR"}      # as in src/digital.h
FT_RATE, FT_LONG = 25000, 3000000                   # samples per second and in 2 minutes, as in src/rxlink.h
ISS = ("ISS", 145.825, "APRS from the International Space Station and SONATE-2 during passes, with Doppler")
QPSK = ("PACKET", 144.95, "3600 bit/s packet (QPSK, IL2P), decoded on DSP core 5")
BEACON = ("GB3NGI", 144.482, "Beacon on Slieve Anorra, Co. Antrim, IO65VB: a measure of conditions")
IDENT = 2                                           # index below: how the stations of QPSK identify, 1200 baud
PACKETS = [APRS, ISS, ("PACKET", 144.95, "1200 baud identification")]                               # at most PK_CH in src/packet.h
LIST = [(b, USB if i == SSB else BETWEEN if CHANNELS[i][0] == "SONATE" else PICTURE if i in PICTURES else INPUT if CHANNELS[i][0] in INPUTS else FM) for i, b in enumerate(BINS)] + [(bin_of(c[1]), PACKET) for c in PACKETS] + [(bin_of(FT8[1]), MODE_FT8), (bin_of(CW[1]), MODE_CW), (bin_of(QPSK[1]), MODE_QPSK), (bin_of(144.3625), MODE_MSK),
                                                                                                    (bin_of(BEACON[1]), MODE_BEACON)]


class Radio(L.Client):
    """dsplink client for mode 2 (src/netapp.h)."""
    def __init__(self, link, net=False):
        """net: 144.330 in place of 144.300."""
        L.Client.__init__(self, link)
        self.list = [(bin_of(NET[1]), USB_UP)] + LIST[1:] if net else LIST
        self.blocks, self.levels, self.missed = {}, [], 0
        self.half, self.slip = [[], []], 0
        self.packet, self.got, self.core1 = None, 0, {}
        self.slow = []                                  # (block, samples) for beacon.py
        self.rec, self.rec_got, self.half_next = None, {12: 0, 13: 0, 15: 0, 16: 0, 17: 0, 18: 0, 19: 0, 20: 0}, None
        self.core2, self.core3, self.core4, self.core5, self.parts = {}, {}, {}, {}, {}
        self.core3b, self.core3c = {}, {}               # CTCSS and MSK144, on core 3 too
        self.core5b = {}                                # WSPR, on core 5 too

    def _take(self, d):
        kind = L.Client._take(self, d)
        if kind == 0x86 and len(d) >= 28 + 2 * AUDIO:
            self.blocks[struct.unpack_from("<I", d, 8)[0]] = d[16:]
        elif kind == 0x87:
            self.slip = struct.unpack_from("<I", d, 12)[0]
            self.levels = [struct.unpack_from("<IHBb", d, 16 + 8 * i) for i in range((len(d) - 16) // 8)]
        elif kind == 0x88 and len(d) == 16 + 10 * STEPS // 2:
            self.half[d[8] & 1] = list(struct.iter_unpack("<IIH", d[16:]))
        elif kind == 0x89 and len(d) >= 32:
            self.packet = d[8:]
        elif kind == 0x8B:
            self.half_next = struct.unpack_from("<I", d, 8)[0]
        elif kind == 0x8E and len(d) >= 32:
            self.core4 = dict(zip(("late", "blocks", "lost", "busy", "tune"), struct.unpack_from("<5I", d, 12)))
        elif kind in (0x8C, 0x8D, 0x8F, 0x90, 0x91, 0x92, 0x93, 0x94):
            self.rec = d[8:]
        return kind

    def open(self, tries=20):
        self.session = L.random.getrandbits(32)
        self.pending.clear()
        self.seq = self.seen = 0
        self.blocks.clear()
        self.ask(1, self.session, 2, tries)
        self.bins = struct.pack("%db" % (2 * len(LIST)), *[v for p in self.list for v in p])
        self.ask(5, len(LIST), self.session, tries)
        self.packets(first=True)
        self.ft8(first=True)
        self.cw(first=True)
        self.qpsk(first=True)
        self.tones(first=True)
        self.msk(first=True)
        self.wspr(first=True)
        self.keyups(first=True)
        self.spectra(first=True)
        self.ssb()
        self.parts.clear()

    def _msg(self, kind, a, b, data=b""):
        return L.Client._msg(self, kind, a, b, self.bins if kind == 5 else data)

    def band(self):
        """(power, power when steady, count) of every step; negative steps last."""
        self.ask(8, 0, self.session)
        self.ask(8, 1, self.session)
        return self.half[0] + self.half[1]

    def ssb(self):
        """Counters of core 4, into core4."""
        try:
            self.ask(14, 0, self.session, 3)
        except SystemExit:                              # being written, or a lost packet
            pass

    def packets(self, first=False):
        """New packets from core 1 as (bytes, receiver, index in PACKETS). first: skip the old ones."""
        out = []
        while True:
            self.packet = None
            try:
                self.ask(9, self.got, self.session, 3)
            except SystemExit:                          # a record is being written, or a lost packet
                return out
            if not self.packet:
                return out
            i, total, blocks, lost, bad, busy = struct.unpack_from("<6I", self.packet)
            self.core1 = {"blocks": blocks, "lost": lost, "bad": bad, "busy": busy}
            if first:
                self.got = total
                return out
            if i >= total:
                return out
            if total - i > 32:                          # overwritten
                self.got = total - 32
                continue
            if len(self.packet) < 36:
                return out                              # not complete yet
            _, n, rx = struct.unpack_from("<3I", self.packet, 24)
            out.append((self.packet[36:36 + n], rx & 255, rx >> 8))
            self.got += 1

    def _records(self, kind, names, stat, size, ring, first):
        """New messages from another core, as bytes. names: its counters, put into stat."""
        out, head = [], 8 + 4 * len(names)
        while True:
            self.rec = None
            try:
                self.ask(kind, self.rec_got[kind], self.session, 3)
            except SystemExit:                          # being written, or a lost packet
                return out
            d = self.rec
            i = struct.unpack_from("<I", d)[0]
            stat.update(zip(names, struct.unpack_from("<%dI" % len(names), d, 8)))
            total = stat["messages"]
            if first:
                self.rec_got[kind] = total
                return out
            if i >= total:
                return out
            if total - i > ring:                        # overwritten
                self.rec_got[kind] = total - ring
                continue
            if len(d) < head + size:
                return out                              # not complete yet
            out.append(d[head:head + size])
            self.rec_got[kind] += 1

    def ft8(self, first=False):
        """New FT8 messages from core 2 as dicts. first: skip the old ones."""
        out = []
        for d in self._records(12, ("blocks", "lost", "busy", "messages", "slots", "work", "late", "other"),
                               self.core2, 60, 32, first):
            block, dt, hz8, snr, kinds, starts = struct.unpack_from("<IiIiII", d)
            text, field = self._fields(d[24:], kinds, starts)
            out.append(dict(field, block=block, dt=dt / 1000.0, hz=round(hz8 / 8.0), snr=snr, text=text))
        return out

    @staticmethod
    def _fields(b, kinds, starts):
        """(text, its stations and locator) of a message of ft8_lib."""
        text = b.split(b"\0")[0].decode("ascii", "replace")
        at = [(starts >> 8 * k) & 255 for k in range(3)] + [255]
        field = [((kinds >> 8 * k) & 255, text[at[k]:at[k + 1] if at[k + 1] < 255 else None].strip())
                 for k in range(3) if at[k] < 255]  # (kind, text), kinds as ftx_field_t in ft8_lib
        return text, {
                    "from": field[1][1] if len(field) > 1 and field[1][0] == 4 else "",
                    "to": field[0][1] if len(field) > 1 else "",
                    "grid": next((t for k, t in field if k == 5 and t[-4:] != "RR73"), "")}

    def msk(self, first=False):
        """New MSK144 messages from core 3 as dicts, as ft8()."""
        out = []
        for d in self._records(17, ("blocks", "lost", "busy", "messages"), self.core3c, 60, 3, first):
            block, hz, snr, how, kinds, starts = struct.unpack_from("<IiiIII", d)
            text, field = self._fields(d[24:], kinds, starts)
            out.append(dict(field, block=block, hz=hz, snr=snr, text=text, fixed=how & 255, sync=how >> 8 & 255, frames=how >> 16))
        return out

    def wspr(self, first=False):
        """New WSPR messages from core 5 as dicts. bits: for wspr.unpack()."""
        out = []
        for d in self._records(18, ("blocks", "lost", "busy", "messages", "periods", "late", "tried"), self.core5b, 28, 24, first):
            block, hz, drift, snr, ms, a, b = struct.unpack_from("<I4i2I", d)
            out.append({"block": block, "hz": hz / 10.0, "drift": drift / 10.0, "snr": snr, "dt": ms / 1000.0, "bits": (a << 32 | b) >> 14})
        return out

    def cw(self, first=False):
        """CW transmissions that have ended, from core 3, as dicts. Long ones come in parts."""
        out = []
        for d in self._records(13, ("blocks", "lost", "busy", "messages", "carriers"), self.core3, 152, 8, first):
            block, hz, snr, wpm, ms, more = struct.unpack_from("<IiiIII", d)
            m = {"block": block, "hz": hz, "snr": snr, "wpm": wpm, "seconds": round(ms / 1000.0, 1),
                 "text": d[24:].split(b"\0")[0].decode("ascii", "replace")}
            p = self.parts.pop(hz, None)
            if p and abs(block - p["block"] - p["seconds"] / BLOCK_S) < 80:       # goes on within 2 s
                m.update(block=p["block"], seconds=round(p["seconds"] + m["seconds"], 1),
                         text=(p["text"] + " " + m["text"]).strip(), snr=max(p["snr"], snr), wpm=p["wpm"])
            if more:
                self.parts[hz] = m
            else:
                out.append(m)
        return out

    def qpsk(self, first=False):
        """New packets from core 5 as (AX.25 frame, block, receiver, bytes repaired, CRC right)."""
        out = []
        for d in self._records(15, ("blocks", "lost", "busy", "messages", "syncs", "bad"), self.core5, 12 + 1040, 8, first):
            block, n, how = struct.unpack_from("<3I", d)
            out.append((d[12:12 + n], block, how & 255, how >> 8 & 255, bool(how >> 16)))
        return out

    def tones(self, first=False):
        """What core 3 found on the FM channels as (block, channel, what, as measured in Hz, deviation in Hz).
        what: the standard CTCSS tone in 1/10 Hz, or another number of tn_msg_t in src/rxlink.h."""
        out = []
        for d in self._records(16, ("blocks", "lost", "busy", "messages"), self.core3b, 20, 8, first):
            block, ch, tone, chz, dev = struct.unpack_from("<5I", d)
            out.append((block, ch, tone, chz / 100.0, dev))
        return out

    def keyups(self, first=False):
        """I and Q of the starts of transmissions on the FM channels, for calls.keyup(): (channel, block, part, shift, bytes)."""
        out = []
        for d in self._records(19, ("messages",), {}, 8 + 1280, 32, first):
            block, what = struct.unpack_from("<2I", d)
            out.append((what & 255, block, what >> 8 & 255, what >> 16, d[8:]))
        return out

    def spectra(self, first=False):
        """Spectra of the repeater inputs, for weak.py: (channel, block, 400 bytes)."""
        out = []
        for d in self._records(20, ("messages",), {}, 8 + weak.BINS, 8, first):
            block, c = struct.unpack_from("<2I", d)
            out.append((c, block, d[8:]))
        return out

    def fetch_audio(self):
        """New audio blocks in order: (channel, signal there or for USB see tuning(),
        block, power, samples). USB comes SSB_LATE blocks after the rest."""
        total = self.status.frames
        if total - self.seen > 140:                     # of MON_RING in src/monitor.h
            self.missed += total - 140 - self.seen
            self.seen = total - 140
        out = []
        while self.seen < total:
            want = range(self.seen, min(total, self.seen + 12))
            for t in range(40):
                left = [i for i in want if i not in self.blocks]
                if not left:
                    break
                for i in left:
                    self.link.send(self._msg(6, i, self.session))
                end = time.monotonic() + 0.03
                while any(i not in self.blocks for i in left) and time.monotonic() < end:
                    if self._take(self.link.recv(0.03)) is None:
                        break
            for i in want:
                d = self.blocks.pop(i, None)
                if d is None:
                    self.missed += 1
                    continue
                c, n, p = struct.unpack_from("<3I", d)
                if c & 255 == len(LIST) - 1:
                    self.slow.append((n, array.array("h", d[12:12 + 2 * AUDIO])))
                    continue
                out.append((c & 255, c >> 16 if c & 255 == SSB else c >> 8 & 1, n, p, array.array("h", d[12:12 + 2 * AUDIO])))
            self.seen = want[-1] + 1
        self.blocks.clear()
        return out


def highpass(x):
    """300 Hz, 4th order Butterworth: removes the CTCSS tone."""
    for q in (0.5412, 1.3066):
        w = 2 * math.pi * 300 / FS
        al, c = math.sin(w) / (2 * q), math.cos(w)
        b0, b1 = (1 + c) / 2 / (1 + al), -(1 + c) / (1 + al)
        a1, a2 = -2 * c / (1 + al), (1 - al) / (1 + al)
        x1 = x2 = y1 = y2 = 0.0
        y = []
        for v in x:
            r = b0 * (v + x2) + b1 * x1 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, v, y1, r
            y.append(r)
        x = y
    return x


F = 256                         # samples per decision: 20 ms


def part(s, f):
    """Share of the energy of s that is at the frequency f."""
    w = 2 * math.pi * f / FS
    c = 2 * math.cos(w)
    a = b = e = 0.0
    for v in s:
        a, b = v + c * a - b, a
        e += v * v
    return 2 * (a * a + b * b - c * a * b) / (len(s) * e + 1e-9)


def keyed(x, out):
    """Mark CW whose tone is not a pure sine (EI2SBR has a strong third
    harmonic). Speech changes pitch; CW stays on one, so look for a pitch that
    many frames of the same 5 s share, then test each frame for it. A noisy
    signal (EI2CYR) has hiss over its tone: after de-emphasis the tone stands out."""
    y, soft = 0.0, []
    for v in x:
        y += 0.14 * (v - y)
        soft.append(y)
    for i0 in range(0, len(out), 250):
        at = [i for i in range(i0, min(len(out), i0 + 250)) if out[i] == "v"]
        look = [x[F * i:F * i + F] for i in at[::max(1, len(at) // 50)]]
        if len(look) < 8:
            continue
        n, f = max((sum(part(s, f) > 0.4 for s in look), f) for f in range(400, 1225, 25))
        if n < 0.2 * len(look):
            continue
        f = max((sum(sorted((part(s, g) for s in look), reverse=True)[:n]), g) for g in range(f - 25, f + 26, 5))[1]
        for i in at:
            for s in (x[F * i:F * i + F], soft[F * i:F * i + F]):
                p = part(s, f)
                if p > 0.35 and p + sum(part(s, k * f) for k in (2, 3, 5) if k * f < 5500) > 0.8:
                    out[i] = "t"
                    break


def frames(x, least=400.0):
    """One letter per 20 ms: q quiet or hiss, t a single tone (CW), v anything else."""
    n = len(x) // F
    rms = [math.sqrt(sum(v * v for v in x[F * i:F * i + F]) / F) for i in range(n)]
    if not n:
        return "", rms
    out, lag = [], 7
    for i in range(n):
        if rms[i] < least:
            out.append("q")
            continue
        s = x[F * i:F * i + F]
        # FM hiss is mostly above 2.5 kHz, speech and tones are below: the
        # similarity of neighbouring samples is under 0.2 for hiss.
        if sum(u * v for u, v in zip(s, s[1:])) < 0.3 * sum(v * v for v in s):
            out.append("q")
            continue
        # For one tone, x[k+7] + x[k-7] is a constant times x[k].
        m, a, b = s[lag:-lag], s[2 * lag:], s[:-2 * lag]
        t = [u + v for u, v in zip(a, b)]
        e = sum(v * v for v in m) or 1e-9
        g = sum(u * v for u, v in zip(t, m)) / e
        res = sum((u - g * v) ** 2 for u, v in zip(t, m))
        out.append("t" if res < 0.12 * (sum(v * v for v in a) + sum(v * v for v in b) + 1e-9) else "v")
    keyed(x, out)
    # Quiet means quiet beside the speech, not beside a louder CW identification.
    talk = [rms[i] for i in range(1, n - 1) if out[i - 1] == out[i] == out[i + 1] == "v"]
    loud = sorted(talk if len(talk) >= 10 else rms)
    quiet = 0.2 * loud[int(0.9 * (len(loud) - 1))]
    out = ["q" if a < quiet else k for a, k in zip(rms, out)]
    return "".join(out), rms


def split(kinds):
    """Frames to keep, and why nothing is kept: (list of bool, reason or None)."""
    n = len(kinds)
    speech = [False] * n
    # Speech has runs of mixed sound. A lone v beside a tone is a key click.
    i = 0
    while i < n:
        j = i
        while j < n and kinds[j] == "v":
            j += 1
        if j - i >= 3:
            speech[i:j] = [True] * (j - i)
        i = max(j, i + 1)
    if sum(speech) < 20:                                # 0.4 s
        return [False] * n, "cw" if kinds.count("t") >= 10 else "empty"
    # Whatever is within 0.5 s of speech stays; longer stretches are dropped
    # if they hold tone (CW) or are at the ends.
    keep, last = [False] * n, None
    at = [i for i in range(n) if speech[i]]
    for i in at:
        if last is None:
            a = max(0, i - 8)
            keep[a:i] = [k != "t" for k in kinds[a:i]]
        elif i - last > 1:
            gap = kinds[last + 1:i]
            keep[last + 1:i] = [len(gap) <= 25 or gap.count("t") < 0.2 * len(gap)] * len(gap)
        keep[i] = True
        last = i
    b = min(n, last + 9)
    keep[last + 1:b] = [k != "t" for k in kinds[last + 1:b]]
    return keep, None


def clean(blocks):
    """Audio of one transmission without CW. Returns (samples or None, reason)."""
    while blocks and not blocks[-1][0]:                 # squelch tail
        blocks = blocks[:-1]
    raw = []
    for sig, pcm in blocks:
        raw.extend(pcm if sig else [0] * AUDIO)
    x = highpass(raw)
    keep, why = split(frames(x)[0])
    if why:
        return None, why
    y, out = 0.0, []
    for i, k in enumerate(keep):
        if k:
            for v in x[F * i:F * i + F]:                # de-emphasis from 300 Hz
                y += 0.14 * (v - y)
                out.append(y)
    peak = max(1.0, sorted(abs(v) for v in out)[int(0.999 * (len(out) - 1))])
    g = min(12.0, 22000.0 / peak)
    return array.array("h", [int(max(-32767, min(32767, v * g))) for v in out]), None


def steady(blocks):
    """Blocks of a channel with a long squelch, ready for clean(): without the offset that Doppler
    gives, and with the pauses, in which there is only noise, cut to one second."""
    out, mean, quiet = [], None, 0
    for sig, pcm in blocks:
        quiet = 0 if sig else quiet + 1
        if sig:
            m = sum(pcm) / len(pcm)
            mean = m if mean is None else mean + 0.1 * (m - mean)
            out.append((sig, [v - mean for v in pcm]))
        elif quiet <= 40:
            out.append((sig, pcm))
    return out


def like_sstv(blocks):
    """Sound that may be a picture even if none was found: most of it, and 8 s or more, is one
    tone that moves between 1100 and 2500 Hz. clean() would take that for CW."""
    x = [v for sig, pcm in steady(blocks) if sig for v in pcm]
    at, n, lag = [], 0, 3
    for i in range(0, len(x) - F, 4 * F):
        s, n = x[i:i + F], n + 1
        e = sum(v * v for v in s) + 1e-9
        f = math.acos(max(-1.0, min(1.0, sum(u * v for u, v in zip(s, s[1:])) / e))) * FS / (2 * math.pi)
        m, a, b = s[lag:-lag], s[2 * lag:], s[:-2 * lag]
        t = [u + v for u, v in zip(a, b)]
        g = sum(u * v for u, v in zip(t, m)) / (sum(v * v for v in m) + 1e-9)
        left = sum((u - g * v) ** 2 for u, v in zip(t, m)) / (sum(v * v for v in a) + sum(v * v for v in b) + 1e-9)
        if 1100 < f < 2500 and left < 0.5:
            at.append(f)
    if len(at) < max(0.6 * n, 8 * FS / (4 * F)):
        return False
    mid = sum(at) / len(at)
    return sum((f - mid) ** 2 for f in at) / len(at) > 40 ** 2


def uncut(blocks):
    """The sound of pictures as it came, only without the offset and the noise at the end. As clean()."""
    last = max(i for i, b in enumerate(blocks) if b[0])
    x, mean = [], sum(blocks[0][1]) / AUDIO
    for _, pcm in blocks[:last + 1]:
        for v in pcm:
            mean += 0.015 * (v - mean)
            x.append(v - mean)
    g = 16000.0 / max(1.0, sorted(abs(v) for v in x[::7])[int(0.98 * len(x[::7]))])
    return array.array("h", [int(max(-32767, min(32767, v * g))) for v in x]), None


def whole(blocks):
    """The sound of a repeater's input as it came, whatever it is: a bare carrier, noise, music. De-emphasised, without the offset and
    the noise at the end. A bare carrier is made louder, but not to full level. As clean()."""
    last = max(i for i, b in enumerate(blocks) if b[0])
    x, y, mean = [], 0.0, sum(blocks[0][1]) / AUDIO
    for _, pcm in blocks[:last + 1]:
        for v in pcm:
            mean += 0.002 * (v - mean)
            y += 0.14 * (v - mean - y)
            x.append(y)
    g = min(8.0, 16000.0 / max(1.0, sorted(abs(v) for v in x[::7])[int(0.98 * len(x[::7]))]))
    return array.array("h", [int(max(-32767, min(32767, v * g))) for v in x]), None


def picture(wav, n):
    """The file of picture n, from 1, of a recording."""
    return "%s_%d.png" % (wav[:-4], n)


def outline(pcm, points=160):
    """Loudest sample in each part of the recording, 0-99, for the waveform."""
    n = len(pcm)
    points = max(1, min(points, n))
    return [max(max(p), -min(p)) * 99 // 32768 for p in
            (pcm[n * i // points:n * (i + 1) // points] for i in range(points))]


def clean_ssb(blocks):
    """The same for USB audio: blocks are (louder than the noise, samples)."""
    x = [v for _, p in blocks for v in p]
    kinds = "".join(k if blocks[F * i // AUDIO][0] else "q" for i, k in enumerate(frames(x, 0)[0]))
    keep, why = split(kinds)
    if why:
        return None, why
    out = [v for i, k in enumerate(keep) if k for v in x[F * i:F * i + F]]
    g = 22000.0 / max(1.0, sorted(abs(v) for v in out)[int(0.995 * (len(out) - 1))])
    return array.array("h", [int(max(-32767, min(32767, v * g))) for v in out]), None


def stations(count):
    """count: blocks for each (Hz, sure). The tunings used for over 1 s, or else the
    commonest one, most used first; and whether the DSP was sure of all of them."""
    out, sure = [], True
    for hz in sorted({h for h, _ in count}, key=lambda h: -count[h, True] - count[h, False]):
        near = [k for k in count if abs(k[0] - hz) <= 40]
        n, s = sum(count[k] for k in near), sum(count[k] for k in near if k[1])
        if all(abs(hz - o) > 80 for o in out) and (n >= 40 or not out):
            out.append(hz)
            sure = sure and 2 * s >= n
    return out, sure


class SsbGate:
    """Squelch for SSB, which has no carrier: the upper sideband must be 3 dB
    stronger than both its own usual noise and the lower sideband now."""
    def __init__(self):
        self.past = collections.deque(maxlen=1200)      # 30 s of block powers
        self.near = collections.deque(maxlen=4)
        self.before = collections.deque(maxlen=14)      # kept from before it opens
        self.floor, self.hang, self.n, self.db = 0.0, 0, 0, None

    def add(self, shift, low, pcm):
        """Returns (blocks to record, True when a transmission has ended)."""
        k = 2.0 ** (tuning(shift)[0] - 14)
        x = [v * k for v in pcm]
        p = 16 * sum(v * v for v in x) / len(x)
        self.past.append(p)
        self.near.append((p, low))
        self.n += 1
        if self.n % 40 == 0 and len(self.past) >= 200:
            self.floor = sorted(self.past)[len(self.past) // 5]
        up, down = sum(a for a, _ in self.near), sum(b for _, b in self.near)
        self.db = dbfs(p / 8)
        b = (p > 2 * max(self.floor, low), x)
        if len(self.near) == 4 and up > 2 * max(4 * self.floor, down):
            first = not self.hang
            self.hang = 60                              # 1.5 s
            if first:
                got = list(self.before) + [b]
                self.before.clear()
                return got, False
        if self.hang:
            self.hang -= 1
            return [b], not self.hang
        self.before.append(b)
        return [], False


def dbfs(power):
    return round(10 * math.log10(max(power, 1) / 2.0 ** 28), 1)


class Activity:
    """The list of frequencies with a signal, for all 12.5 kHz steps the dongle
    receives, kept in activity.json. Two ways to be active: a steady envelope
    (FM, a carrier), counted by the DSP for every block, or, for anything else
    such as SSB, 8 dB over that step's usual noise when looked at."""
    EDGE, GAP, KEEP_DAYS = 93, 2.0, 10                  # steps either side, s, days

    def __init__(self, folder=FOLDER):
        self.path = os.path.join(folder, "activity.json")
        self.lock, self.list, self.saved, self.dirty = threading.Lock(), {}, 0.0, False
        try:
            with open(self.path, encoding="utf-8") as f:
                for e in json.load(f):
                    self.list["%.4f" % e["mhz"]] = {k: e[k] for k in ("mhz", "first", "last", "times", "seconds", "db")}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self.water_path, self.water, self.water_new = os.path.join(folder, "water.json"), {}, False
        try:
            with open(self.water_path, encoding="utf-8") as f:
                self.water = {int(k): {int(i): c for i, c in v.items()} for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            self.from_recordings(folder)
        self.reset()

    # The last 24 hours, for the waterfall: water[t // SLOT][step] = [strongest dB, seconds];
    # step from 0 at the lowest frequency; step -1 is there if the DSP was measuring then.
    SLOT = 600

    def cell(self, slot, i, db, sec):
        c = self.water.setdefault(slot, {}).setdefault(i, [-99.9, 0.0])
        c[0], c[1] = max(c[0], db), round(min(self.SLOT, c[1] + sec), 1)
        self.water_new = True

    def from_recordings(self, folder):
        """The first time there is only the log of the recordings to go by."""
        try:
            with open(os.path.join(folder, "log.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        t, left = time.mktime(time.strptime(e["time"], "%Y-%m-%d %H:%M:%S")), float(e["seconds"])
                        i = bin_of(e["mhz"]) + self.EDGE
                        if t < time.time() - 86400 or not 0 <= i <= 2 * self.EDGE:
                            continue
                        while left > 0:
                            part = min(left, self.SLOT - t % self.SLOT)
                            self.cell(int(t // self.SLOT), i, e["db"], part)
                            t, left = t + part, left - part
                    except (ValueError, KeyError, TypeError):
                        pass
        except OSError:
            pass

    def waterfall(self, now=None):
        """rows: 144 periods of 10 minutes, newest first: (measured, [[step, dB, seconds], ...])."""
        top = int((now or time.time()) // self.SLOT)
        with self.lock:
            rows = [self.water.get(top - k, {}) for k in range(86400 // self.SLOT)]
            return {"slot": self.SLOT, "top": top * self.SLOT,
                    "rows": [[int(-1 in v), [[i] + c for i, c in sorted(v.items()) if i >= 0]] for v in rows]}

    def reset(self):
        """The DSP has started counting from 0."""
        self.old, self.floor, self.at, self.now = [0] * STEPS, [], None, {}
        self.power = []                                 # of each step, at the last look

    def add(self, band, now=None):
        """band: (power, power when steady, count) of each step."""
        now = now or time.time()
        gone = min(1.0, now - self.at) if self.at else 0.0
        self.at = now
        p = self.power = [b[0] for b in band]
        if not self.floor:
            self.floor = [max(1.0, v) for v in p]
        up = [v > 6.3 * f for v, f in zip(p, self.floor)]
        if sum(up) > 36:                                # overload: everything rises
            up = [False] * STEPS
        for b in range(STEPS):                            # quick to fall, slow to rise
            f = self.floor[b]
            self.floor[b] = max(1.0, f + (p[b] - f) * (0.2 if p[b] < f else 0.0005 if up[b] else 0.01))
        slot = int(now // self.SLOT)
        with self.lock:
            if -1 not in self.water.get(slot, {}):
                self.cell(slot, -1, 0.0, 0.0)
            for b in range(-self.EDGE, self.EDGE + 1):
                i, n = b % STEPS, 0
                n, self.old[i] = (band[i][2] - self.old[i]) & 65535, band[i][2]
                other = (b and up[i] and p[i] > max(p[i - 1], p[(i + 1) % STEPS]) and p[-b % STEPS] < 2 * p[i]
                         and max(p[(i + d) % STEPS] for d in (-3, -2, 2, 3)) < 1000 * p[i])
                s = self.now.get(b)
                if s and now - s["last"] > self.GAP:
                    del self.now[b]
                    s = None
                if not n and not other:
                    continue
                if not s:
                    s = self.now[b] = {"start": now, "sec": 0.0, "power": 0, "entry": None, "looks": 0, "n": 0}
                more = max(n * BLOCK_S, gone if other else 0.0)
                s["last"], s["looks"], s["n"] = now, s["looks"] + 1, s["n"] + n
                s["power"] = max(s["power"], band[i][1] if n else 0, p[i] if other else 0)
                s["sec"] += more
                e = s["entry"]
                if e is None:
                    # At least 0.1 s of a steady signal, or seen twice: not a click.
                    if s["n"] < 4 and s["looks"] < 2:
                        continue
                    mhz = round(CENTRE + b * STEP, 4)
                    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s["start"]))
                    e = s["entry"] = self.list.setdefault("%.4f" % mhz, {
                        "mhz": mhz, "first": when, "last": when, "times": 0, "seconds": 0.0, "db": -99.9})
                    e["times"] += 1
                    more = s["sec"]
                e["seconds"] = round(e["seconds"] + more, 2)
                e["last"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
                e["db"] = max(e["db"], dbfs(s["power"]))
                self.cell(slot, b + self.EDGE, dbfs(max(band[i][1] if n else 0, p[i])), more)
                self.dirty = True
        if now - self.saved > 30:
            self.save(now)

    def levels(self):
        """dB of each step, lowest frequency first; None at the dongle's centre.
        Empty when nothing is being received."""
        p, at = self.power, self.at
        if not p or not at or time.time() - at > 3:
            return []
        return [dbfs(p[b % STEPS]) if b else None for b in range(-self.EDGE, self.EDGE + 1)]

    def entries(self):
        """Lowest frequency first."""
        names = {"%.4f" % (CENTRE + bin_of(c[1]) * STEP): c[0] for c in CHANNELS + [NET, APRS, ISS, FT8, CW]}
        with self.lock:
            live = {"%.4f" % (CENTRE + b * STEP) for b, s in self.now.items()
                    if s["entry"] and self.at and self.at - s["last"] < 1 and time.time() - self.at < 3}
            return [dict(self.list[k], channel=names.get(k, ""), now=k in live) for k in sorted(self.list)]

    def save(self, now=None):
        """Drops what has not been heard for KEEP_DAYS. A failure is not fatal."""
        self.saved = now or time.time()
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.saved - 86400 * self.KEEP_DAYS))
        with self.lock:
            old = [k for k, e in self.list.items() if e["last"] < cut]
            for k in old:
                del self.list[k]
            if self.water_new:
                for k in [k for k in self.water if k < (self.saved - 90000) // self.SLOT]:
                    del self.water[k]
                try:
                    with open(self.water_path + ".new", "w", encoding="utf-8") as f:
                        json.dump(self.water, f, separators=(",", ":"))
                    os.replace(self.water_path + ".new", self.water_path)
                    self.water_new = False
                except OSError as e:
                    print("Could not save the waterfall: %s" % e, file=sys.stderr)
            if not old and not self.dirty:
                return
            try:
                with open(self.path + ".new", "w", encoding="utf-8") as f:
                    json.dump([self.list[k] for k in sorted(self.list)], f, indent=0)
                os.replace(self.path + ".new", self.path)
                self.dirty = False
            except OSError as e:
                print("Could not save the list of frequencies: %s" % e, file=sys.stderr)


class Records:
    """A list kept in a file, one JSON line each, for KEEP_DAYS."""
    KEEP_DAYS, NAME, KEYS = 10, "", ()

    def __init__(self, folder=FOLDER):
        self.path = os.path.join(folder, self.NAME)
        self.lock, self.list, self.day = threading.Lock(), [], ""
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        self.list.append({k: e.get(k, APRS[1]) if k == "mhz" else e.get(k) if k in ("quiet", "spectrum", "key", "jt65", "meteors", "flight", "km", "high") else e[k] for k in self.KEYS})
                    except (ValueError, KeyError, TypeError):
                        pass
        except OSError:
            pass

    def put(self, e, now):
        """e has a "time"; now: seconds since 1970, to find the ones too old."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 86400 * self.KEEP_DAYS))
        with self.lock:
            self.list.append(e)
            try:
                if self.day != e["time"][:10]:          # once a day, leave out the old ones
                    self.day = e["time"][:10]
                    self.list = [x for x in self.list if x["time"] >= cut]
                    with open(self.path + ".new", "w", encoding="utf-8") as f:
                        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in self.list)
                    os.replace(self.path + ".new", self.path)
                else:
                    with open(self.path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(e, ensure_ascii=False) + "\n")
            except OSError as x:
                print("Could not save to %s: %s" % (self.NAME, x), file=sys.stderr)

    def newest(self, n=100):
        with self.lock:
            return self.list[:-n - 1:-1]


class Packets(Records):
    """APRS packets heard."""
    NAME, KEYS = "packets.jsonl", ("time", "mhz", "from", "path", "info")

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.gate, self.oscar = aprsis.Gate(aprsis.station(folder)), oscarwatch.Reports(folder)

    def add(self, frame, ch=0, now=None):
        now = now or time.time()
        self.gate.add(frame, now)
        head, _, info = L.text(frame).partition(":")
        src, _, path = head.partition(">")
        self.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "mhz": PACKETS[ch][1], "from": src, "path": path, "info": info}, now)
        if PACKETS[ch] == ISS:
            self.oscar.packet(src, path.partition(",")[2], now)

    def shown(self):
        """For the page: (packets, newest first; stations of 144.800). A station that beacons all
        day must not push the others off: the newest 100 of the satellites, and 20 of each station."""
        out, count, sats = [], {}, 0
        with self.lock:
            for e in reversed(self.list):
                if e["mhz"] == ISS[1]:
                    sats += 1
                    if sats <= 100:
                        out.append(e)
                    continue
                s = count.setdefault(e["from"], {"from": e["from"], "n": 0, "last": e["time"]})
                s["n"] += 1
                if s["n"] <= 20 and len(count) <= 100:
                    out.append(e)
        return out, list(count.values())[:100]


class Ft8Log(Records):
    """FT8 messages heard. time: the start of their 15 s."""
    NAME, KEYS = "ft8.jsonl", ("time", "from", "to", "grid", "snr", "dt", "hz", "text")

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.reporter = P.Reporter(P.station(folder))

    def add(self, m, start):
        """m: from Radio.ft8(); start: UTC of block 0."""
        at = round((start + m["block"] * BLOCK_S) / 15) * 15
        self.put(dict({k: m[k] for k in self.KEYS[1:]}, time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))), at)
        self.reporter.add(m["from"], m["grid"], FT8[1] * 1e6 + m["hz"], m["snr"], at)

    def km(self, grid):
        """Great circle from our own locator, between the middles of the two squares; None if one is not known."""
        try:
            a, b = ([math.radians(v) for v in place(g)] for g in (self.reporter.station["locator"], grid))
        except (TypeError, KeyError, ValueError):
            return None
        h = math.sin((b[0] - a[0]) / 2) ** 2 + math.cos(a[0]) * math.cos(b[0]) * math.sin((b[1] - a[1]) / 2) ** 2
        return round(2 * 6371 * math.asin(min(1.0, math.sqrt(h))))

    def furthest(self):
        """The station heard with a locator furthest away, None if there is none or our own
        locator is not known."""
        best = None
        with self.lock:
            grids = {(e["from"], e["grid"]): e["time"] for e in self.list if e["grid"]}
        for (call, grid), when in grids.items():
            km = self.km(grid)
            if km is not None and (not best or km > best["km"]):
                best = {"call": call, "grid": grid, "km": km, "time": when}
        return best


class MskLog(Ft8Log):
    """MSK144 messages heard. hz: from 144.3615 MHz, the middle of the signal."""
    NAME, KEYS = "msk144.jsonl", ("time", "from", "to", "grid", "snr", "hz", "text", "frames")

    def __init__(self, folder, reporter):
        Records.__init__(self, folder)
        self.reporter = reporter                        # FT8's: one packet in 5 minutes is all it may send

    def add(self, m, start):
        at = start + m["block"] * BLOCK_S
        self.put(dict({k: m[k] for k in self.KEYS[1:]}, time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))), at)
        self.reporter.add(m["from"], m["grid"], MSK[1] * 1e6 + 1500 + m["hz"], m["snr"], at, "MSK144")


class WsprLog(Ft8Log):
    """WSPR messages heard. time: the start of their 2 minutes; hz: from 144.4905 MHz; from: "" if the
    station sent only the hash of its callsign and the callsign itself was never heard."""
    NAME, KEYS = "wspr.jsonl", ("time", "from", "grid", "dbm", "snr", "dt", "hz", "drift")

    def __init__(self, folder, reporter):
        Records.__init__(self, folder)
        self.reporter = reporter                        # only for our own locator
        self.net = wsprnet.Reporter(wsprnet.station(folder))

    def add(self, m, start):
        with self.lock:
            known = {e["from"] for e in self.list if e["from"]}
        t = wspr.unpack(m["bits"], sorted(known))
        if t:
            at = round((start + m["block"] * BLOCK_S) / 120) * 120
            self.put(dict({k: m[k] for k in self.KEYS[4:]}, grid=t[1], dbm=t[2], time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), **{"from": t[0]}), at)
            self.net.add(t[0], t[1], t[2], WSPR[1] * 1e6 + m["hz"], m["snr"], m["dt"], m["drift"], at)

    def furthest(self):
        f = Ft8Log.furthest(self)
        return f if f and f["call"] else None


def is_morse(m):
    """False for what noise, voice or data make of the Morse decoder: unknown
    characters, or hardly anything but the shortest letters."""
    t = m["text"].replace(" ", "")
    return (len(t) >= 4 and 6 <= m["wpm"] <= 50 and t.count("*") <= 0.15 * len(t)
            and sum(c in "EIT" for c in t) <= 0.6 * len(t))


class CwLog(Records):
    """CW heard on 144.050 MHz, one entry for each transmission (or part of a long one)."""
    NAME, KEYS = "cw.jsonl", ("time", "mhz", "snr", "wpm", "seconds", "text")

    def add(self, m, start):
        at = start + m["block"] * BLOCK_S
        self.put(dict({k: m[k] for k in self.KEYS[2:]}, mhz=round(CW[1] + m["hz"] / 1e6, 5),
                      time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))), at)


class QpskLog(Records):
    """Packets heard on 144.950 MHz."""
    NAME, KEYS = "qpsk.jsonl", ("time", "mhz", "from", "to", "kind", "info")

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.reporter = packetmap.Reporter(packetmap.station(folder))

    def ident(self, frame, now=None):
        """The stations also identify in 1200 baud AX.25. Shown here, not reported."""
        t, now = packetmap.trace(frame), now or time.time()
        if t:
            self.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "mhz": QPSK[1], "from": t[0]["srce"], "to": t[0]["dest"],
                      "kind": "Identification, 1200 baud", "info": t[1]}, now)

    def add(self, p, start):
        """p: from Radio.qpsk(); start: UTC of block 0."""
        frame, block, _, _, sure = p
        t, at = packetmap.trace(frame), start + block * BLOCK_S
        if not t:
            return
        d, line = t
        seq = " ".join("%s%d" % (n, d[k]) for n, k in (("R", "rseq"), ("S", "tseq")) if k in d)
        self.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), "mhz": QPSK[1], "from": d["srce"], "to": d["dest"],
                  "kind": (KINDS.get(d["l2Type"], d["l2Type"]) + " " + seq).strip() + ("" if sure else ", CRC not right"), "info": line}, at)
        if sure:
            self.reporter.add(d, QPSK[1], at)


KINDS = {"C": "Connect", "D": "Disconnect", "UA": "Accepted", "DM": "Not connected", "UI": "Broadcast", "I": "Data",
         "RR": "Received", "RNR": "Busy", "REJ": "Repeat", "SREJ": "Repeat one"}


class DigitalLog(Records):
    """Digital voice heard on the FM channels: which mode, not who. The recordings themselves are noise and not kept.
    Also the calls of analogue radios: DTMF, 1750 Hz and DCS."""
    NAME, KEYS = "digital.jsonl", ("time", "channel", "mhz", "mode")

    def add(self, c, mode, now=None):
        now = now or time.time()
        self.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "channel": CHANNELS[c][0], "mhz": CHANNELS[c][1], "mode": DIGITAL.get(mode, mode)}, now)

    def shown(self, public, n=200):
        """Newest first. The digits can be the commands of a repeater: not for guests."""
        return [e for e in self.newest(100000) if not (public and e["mode"].startswith("DTMF"))][:n]


class PrintLog(Records):
    """What sets one transmitter apart from others, see calls.fingerprint(): of every FM transmission of half a second or more."""
    NAME, KEYS = "prints.jsonl", ("time", "channel", "seconds", "db", "hz", "rms", "start", "tone", "quiet", "spectrum", "key")


class WeakLog(Records):
    """Carriers on the inputs of the repeaters, most of them too weak for the squelch, see weak.py. output: the repeater came on; open: the squelch opened too."""
    KEEP_DAYS, NAME, KEYS = 90, "carriers.jsonl", ("time", "channel", "seconds", "hz", "db", "output", "open")

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.rows, self.wait, self.last = {}, [], {}

    def add(self, c, block, spec, power, offset, now):
        """power: of all steps now; now: time at which this spectrum ended."""
        name = CHANNELS[c][0]
        e = self.rows.setdefault(c, weak.Weak(20 if BINS[c] == 0 else 0)).add(block, spec)
        if e:
            db = 10 * math.log10(e["power"] or 1e-20)
            b, level = BINS[c], lambda k: dbfs(power[k % STEPS]) if len(power) == STEPS else -99.0
            if max([level(b + d) for d in (-2, -1, 1, 2)] + ([level(-b)] if b else [])) > db + 25:      # it leaks from beside, or is the mirror image of another
                return
            t = now - (block - e["block"]) * BLOCK_S
            self.wait.append((now, t, {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), "channel": name, "seconds": round(e["blocks"] * BLOCK_S, 1),
                                       "hz": round(e["hz"] - offset - (CHANNELS[c][1] - CENTRE - b * STEP) * 1e6), "db": round(db, 1)}))

    def shown(self, known, n=200):
        """For the page, newest first. fits: numbers of the stations whose carrier is within interference.NEAR Hz; that alone says little."""
        all = [(s["n"], s["hz"]) for s in known.shown() if s["n"] and s["hz"] is not None]
        return [dict(e, fits=[k for d, k in sorted((abs(hz - e["hz"]), k) for k, hz in all) if d <= interference.NEAR][:3]) for e in self.newest(n)]

    def tick(self, open, now):
        """open: names of the channels with a signal now. What has ended is noted 3 s later, for the repeater can come on late."""
        for name in open:
            self.last[name] = now
        for w in [w for w in self.wait if now - w[0] > 3]:
            self.wait.remove(w)
            e = w[2]
            self.put(dict(e, output=self.last.get(e["channel"][:-3], 0) >= w[1] - 1, open=self.last.get(e["channel"], 0) >= w[1] - 1), now)


class AircraftLog(Records):
    """Reflections of GB3NGI by aircraft, see aircraft.py. One line for each time one is seen; n: the number of the aircraft; flight, km from here, high in m: see adsb.py, None: not known."""
    NAME, KEYS = "aircraft.jsonl", ("time", "n", "doppler", "drift", "db", "flight", "km", "high")

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.flights = adsb.Flights(adsb.station(folder))
        self.flights.start()

    def look(self, x, hz, at, rest=None):
        """x: one cycle that began at `at`; hz: where the beacon is."""
        stamp = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
        for e in aircraft.echoes(x, hz, rest):
            t, sure = at + e.pop("at"), e.pop("sure")
            with self.lock:
                last = {v["n"]: v for v in self.list[-20:]}
            n = aircraft.goes_on([(k, time.mktime(time.strptime(v["time"], "%Y-%m-%d %H:%M:%S")), v["doppler"], v["drift"]) for k, v in last.items()], t, e)
            if n or sure:
                self.put(dict(e, time=stamp(t), n=n or max(last, default=0) + 1, **(self.flights.find(t, e["doppler"], e["drift"]) or dict.fromkeys(("flight", "km", "high")))), t)

    def shown(self, n=100):
        """One entry for each aircraft, newest first. crossed: about when its Doppler shift went through 0, if that was within 3 minutes.
        flight: the one it fitted most often, km and high when it fitted last."""
        out = {}
        for e in self.newest(1000)[::-1]:
            out.setdefault(e["n"], []).append(e)
        all = []
        for seen in list(out.values())[::-1][:n]:
            near, crossed = min(seen, key=lambda e: abs(e["doppler"])), None
            if near["drift"] < 0 and abs(near["doppler"] / near["drift"]) <= 180:
                crossed = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.mktime(time.strptime(near["time"], "%Y-%m-%d %H:%M:%S")) - near["doppler"] / near["drift"]))
            all.append({"time": seen[0]["time"], "last": seen[-1]["time"], "seen": len(seen), "from": seen[0]["doppler"], "to": seen[-1]["doppler"], "drift": near["drift"], "db": max(e["db"] for e in seen), "crossed": crossed})
            names = [e["flight"] for e in seen if e["flight"]]
            name = max(names, key=names.count) if names else None
            all[-1].update(next(({k: e[k] for k in ("flight", "km", "high")} for e in seen[::-1] if name and e["flight"] == name), dict.fromkeys(("flight", "km", "high"))))
        return all


class MeteorLog(Records):
    """Meteors that reflected GB3NGI, see meteor.py."""
    NAME, KEYS = "meteors.jsonl", ("time", "ms", "hz", "db")

    def shown(self, beacons, now=None):
        """beacons: BeaconLog.recent(). Counted are the cycles in which meteors were looked for, 38 s of plain carrier each time. minutes: how long that is; hour: meteors an hour, None: too short to tell."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime((now or time.time()) - 86400))
        n, minutes = sum(e["time"] >= cut for e in self.newest(5000)), sum(e["meteors"] is not None for e in beacons) * 38 / 60
        return {"entries": self.newest(200), "day": n, "minutes": round(minutes), "hour": round(n / minutes * 60, 1) if minutes >= 60 else None}


class BeaconLog(Records):
    """GB3NGI, one entry every 2 minutes, heard or not. hz: how far off the dongle is, at least mostly."""
    NAME, KEYS = "beacon.jsonl", ("time", "db", "hz", "heard", "jt65", "meteors")
    CYCLE = int(beacon.CYCLE * beacon.RATE)

    def __init__(self, folder=FOLDER):
        Records.__init__(self, folder)
        self.cycle, self.got, self.aircraft, self.meteors = None, [], AircraftLog(folder), MeteorLog(folder)

    def add(self, block, pcm, start):
        """160 complex samples that end with this block; start: UTC of the first sample of all."""
        t = start + (block - 7) * BLOCK_S
        n = int(t // beacon.CYCLE)
        if n != self.cycle:
            if self.got and sum(len(p) for _, p in self.got) > 1.9 * self.CYCLE:
                threading.Thread(target=self.look, args=(self.cycle, self.got), daemon=True).start()
            self.cycle, self.got = n, []
        self.got.append((int(round((t - n * beacon.CYCLE) * beacon.RATE)), pcm))

    def look(self, cycle, got):
        x = [0j] * (self.CYCLE + 200)                   # what was lost stays silent
        for at, p in got:
            x[at:at + len(p) // 2] = [complex(a, b) for a, b in zip(p[::2], p[1::2])]
        m = beacon.measure(x[:self.CYCLE], lambda: time.sleep(0.01))
        if m:
            at = cycle * beacon.CYCLE
            seen = meteor.pings(x[:self.CYCLE], m[1], lambda: time.sleep(0.01)) if m[2] else None
            self.put({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), "db": m[0], "hz": m[1], "heard": m[2], "jt65": jt65.decode(x, m[1] + beacon.TONE, beacon.RATE, lambda: time.sleep(0.01)) if m[2] else None,
                      "meteors": None if seen is None else len(seen)}, at)
            if m[2]:
                self.aircraft.look(x[:self.CYCLE], m[1], at, lambda: time.sleep(0.01))
                for e in seen:
                    t = at + e.pop("at")
                    self.meteors.put(dict(e, time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))), t)

    def offset(self, now=None):
        """Hz that the dongle reads too high, all over the band: the middle one of the last hour's
        measurements, as it changes with temperature; or else of the last 5. 0 if the beacon was never heard."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime((now or time.time()) - 3600))
        with self.lock:
            v = [(e["time"], e["hz"]) for e in self.list if e["heard"]]
        v = sorted(hz for t, hz in v[-30:] if t >= cut) or sorted(hz for _, hz in v[-5:])
        return v[len(v) // 2] if v else 0.0

    def recent(self, now=None):
        """The last 24 hours, newest first."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime((now or time.time()) - 86400))
        return [e for e in self.newest(720) if e["time"] >= cut]


class OpeningLog(Records):
    """When 2 m was open, see opening.py."""
    NAME, KEYS = "openings.jsonl", ("time", "why")


class SlotClock:
    """UTC of the first sample the DSP got. Samples reach the PC in bursts and late,
    never early, so the smallest delay of the last 10 to 20 s is the right one."""
    def __init__(self):
        self.old = self.new = None
        self.until, self.sent = 0.0, None

    def add(self, n, now):
        """n samples have arrived in all."""
        t = now - n / RATE
        if now > self.until:
            self.old, self.new, self.until = self.new, None, now + 10
        self.new = t if self.new is None else min(t, self.new)

    def start(self):
        return min(t for t in (self.old, self.new) if t is not None)

    def phase(self):
        """Position in the 2 minutes for the DSP if it is new or off by over 20 ms, or None.
        Needs a full 10 s first."""
        if self.old is None:
            return None
        t = self.start()
        if self.sent is not None and abs(t - self.sent) < 0.02:
            return None
        self.sent = t
        return int(round(t % 120 * FT_RATE)) % FT_LONG


class Log:
    """Turns audio blocks into WAV files and lines of log.jsonl."""
    MAX_BLOCKS = 23400                                  # 10 minutes in one file
    MAX_PICTURES = 46800                                # 20 where pictures are sent: a long one must not be cut
    GAP = 400                                           # blocks that may be missing there: 10 s
    KEEP_DAYS = 10                                      # older recordings are deleted

    def __init__(self, folder=FOLDER, on_entry=None):
        self.folder, self.on_entry = folder, on_entry
        self.path = os.path.join(folder, "log.jsonl")
        os.makedirs(folder, exist_ok=True)
        self.lock, self.entries = threading.Lock(), []
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        self.entries.append(json.loads(line))
                    except ValueError:
                        pass                            # cut short by a power failure
        self.gate, self.net = SsbGate(), False          # net: the USB channel is NET
        self.activity = Activity(folder)
        self.packets = Packets(folder)
        self.ft8 = Ft8Log(folder)
        self.msk = MskLog(folder, self.ft8.reporter)
        self.wspr = WsprLog(folder, self.ft8.reporter)
        self.cw = CwLog(folder)
        self.qpsk = QpskLog(folder)
        self.beacon = BeaconLog(folder)
        self.digital = DigitalLog(folder)
        self.prints, self.known = PrintLog(folder), interference.Stations(folder)
        if self.known.empty:                            # the database is new
            for p in [p for p in self.prints.newest(1000000)[::-1] if interference.direct(p["channel"])]:
                self.known.add(p)
        self.openings = OpeningLog(folder)
        self.weak = WeakLog(folder)
        self.open, self.counts, self.early = {}, collections.Counter(), collections.deque(maxlen=60)
        self.work = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def add(self, c, sig, block, power, pcm):
        if c >= len(CHANNELS):
            return
        if c == SSB:
            got, end = self.gate.add(sig, power, pcm)
            if got:
                t = self.open.setdefault(c, {"start": time.time() - BLOCK_S * (len(got) + SSB_LATE), "blocks": [], "power": 0, "tuned": collections.Counter(), "net": self.net})
                t["blocks"] += got
                if got[-1][0]:                          # loud: count how it was tuned
                    t["tuned"][tuning(sig)[1:]] += 1
                t["next"] = block + 1
                t["power"] = max(t["power"], 10 ** (self.gate.db / 10) * 2.0 ** 28)
                if end or len(t["blocks"]) >= self.MAX_BLOCKS:
                    self.close(c)
            return
        t, tones = self.open.get(c), None
        if t and c in PICTURES and 0 < block - t["next"] <= self.GAP:      # lost ones: keep the time, or the picture shifts
            t["blocks"] += [(0, array.array("h", bytes(2 * AUDIO)))] * (block - t["next"])
            t["next"] = block
        if t and (block != t["next"] or len(t["blocks"]) >= (self.MAX_PICTURES if c in PICTURES else self.MAX_BLOCKS)):
            tones = {k: t[k][-1:] for k in ("ctcss", "dcs") if t.get(k)} if block == t["next"] else None      # only cut for its length
            self.close(c)
            t = None
        if not t:
            t = self.open[c] = {"start": time.time() - BLOCK_S, "blocks": [], "power": 0}
            if tones:
                t.update(tones)
        t["blocks"].append((sig, pcm))
        t["next"] = block + 1
        t["power"] = max(t["power"], power)

    def tone(self, block, c, what, measured=0, dev=0):
        """What core 3 found, see Radio.tones(). It goes with the recording that has this block; digital voice into its own list."""
        if what in DIGITAL:
            return self.digital.add(c, what)
        t = self.open.get(c)
        if c == SSB or not t or not t["next"] - len(t["blocks"]) <= block <= t["next"] + 8:
            return
        if what >= calls.DCS:
            kind, v = "dcs", calls.dcs(what - calls.DCS)
        elif what == calls.BURST:
            kind, v = "burst", True
        elif calls.DTMF <= what < calls.DTMF + 16:
            return t.setdefault("digits", []).append((block, calls.DIGITS[what - calls.DTMF]))
        else:
            kind, v = "ctcss", what / 10.0
            t.setdefault("measured", (measured, dev))
        if v not in t.setdefault(kind, []):
            t[kind].append(v)

    def keyup(self, c, block, *part):
        """See Radio.keyups(). It can come before the audio of its block: then it waits for the next one."""
        self.early.append((c, block) + part)
        t = self.open.get(c)
        if t and c != SSB:
            for p in [p for p in self.early if p[0] == c and t["next"] - len(t["blocks"]) - 1 <= p[1] <= t["next"] + 8]:
                self.early.remove(p)
                t.setdefault("key", []).append(p[1:])

    def close(self, c):
        t = self.open.pop(c)
        if sum(b[0] for b in t["blocks"]) >= 8:         # under 0.2 s: a click
            self.work.put((c, t))

    def tick(self, block):
        """Close the channels that have been quiet since `block`."""
        for c in [c for c, t in self.open.items() if t["next"] < block - (self.GAP if c in PICTURES else 0) and c != SSB]:       # its gate closes that one
            self.close(c)

    def transmissions(self, n):
        """Of a station of stations.db, for the page."""
        with self.lock:
            entries = list(self.entries)
        return self.known.transmissions(n, entries)

    def finish(self):
        self.early.clear()
        for c in list(self.open):
            self.close(c)
        self.work.join()

    def expire(self, now=None):
        """Delete recordings older than KEEP_DAYS. Returns how many went."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime((now or time.time()) - 86400 * self.KEEP_DAYS))
        return self.remove(lambda e: e["time"] < cut)

    def remove(self, which):
        """Delete the recordings for which which(entry) is true, and their lines in log.jsonl.
        Only files named in the log are touched. Returns how many went."""
        root, gone, keep, wish = os.path.realpath(self.folder), set(), [], which
        which = lambda e: wish(e) and not self.known.has(e)     # marked as interference: stays
        with self.lock:
            if not any(which(e) for e in self.entries):
                return 0
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        old = which(e)
                        p = os.path.realpath(os.path.join(root, e["file"]))
                    except (ValueError, KeyError, TypeError):
                        keep.append(line)
                        continue
                    if old and p.startswith(root + os.sep) and p.endswith(".wav"):
                        try:
                            os.remove(p)
                        except FileNotFoundError:
                            pass
                        except OSError:                 # in use: next time
                            keep.append(line)
                            continue
                        gone.add(e["id"])
                        try:
                            os.remove(p[:-4] + ".json")     # its transcript
                        except OSError:
                            pass
                        for i in range(len(e.get("pictures") or [])):
                            try:
                                os.remove(picture(p, i + 1))
                            except OSError:
                                pass
                        try:
                            os.rmdir(os.path.dirname(p))    # only works when empty
                        except OSError:
                            pass
                    else:
                        keep.append(line)
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(self.path + ".new", self.path)
            self.entries = [e for e in self.entries if e["id"] not in gone]
        return len(gone)

    def _worker(self):
        due = 0
        while True:
            if time.monotonic() >= due:                 # at the start, then hourly
                due = time.monotonic() + 3600
                try:
                    self.expire()
                except Exception as e:
                    self.counts["errors"] += 1
                    print("Could not delete old recordings: %s" % e, file=sys.stderr)
            try:
                c, t = self.work.get(timeout=max(1, due - time.monotonic()))
            except queue.Empty:
                continue
            try:
                self._save(c, t)
            except Exception as e:                      # keep recording the others
                self.counts["errors"] += 1
                print("Could not save a recording: %s" % e, file=sys.stderr)
            finally:
                self.work.task_done()

    def _pictures(self, blocks):
        """Pictures in one transmission, [] if there are none or the decoder is not built."""
        if not sstv.ready():
            return []
        try:
            return sstv.pictures(b"".join(p.tobytes() for _, p in blocks), FS)
        except (OSError, ValueError, subprocess.SubprocessError) as e:      # still save the sound
            self.counts["errors"] += 1
            print("Could not look for pictures: %s" % e, file=sys.stderr)
            return []

    def pictures(self, n=100):
        """The newest pictures, newest first."""
        with self.lock:
            return [dict(p, id=e["id"], n=i + 1, channel=e["channel"], mhz=e["mhz"], db=e["db"])
                    for e in reversed(self.entries) if e.get("pictures") for i, p in reversed(list(enumerate(e["pictures"])))][:n]

    def _save(self, c, t):
        found, seen = [], None
        dialled = calls.dialled(t.get("digits", ()))
        for v in ["DTMF " + s for s in dialled] + ["1750 Hz tone"] * ("burst" in t) + ["DCS " + s for s in t.get("dcs", ())]:
            self.digital.add(c, v, t["start"])          # also if there are no words, when the recording goes
        if c != SSB and c not in PICTURES:              # those move by Doppler
            seen = calls.fingerprint(t["blocks"], self.beacon.offset() + (CHANNELS[c][1] - CENTRE - BINS[c] * STEP) * 1e6)
        if seen:
            seen = dict({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t["start"])), "channel": CHANNELS[c][0], "seconds": round(len(t["blocks"]) * BLOCK_S, 1),
                                  "db": dbfs(t["power"]), "tone": t.get("measured"), "key": calls.keyup(t.get("key", ()))}, **seen)
            if interference.direct(CHANNELS[c][0]):
                self.known.add(seen)
            self.prints.put(seen, t["start"])
            self.known.keep(seen, t.get("key", ()))
        if c in PICTURES:
            found = self._pictures(t["blocks"])
            pcm, why = (uncut if found or like_sstv(t["blocks"]) else lambda b: clean(steady(b)))(t["blocks"])
        else:
            pcm, why = (clean_ssb if c == SSB else clean)(t["blocks"])
            if CHANNELS[c][0] in INPUTS and seen and (why or len(pcm) < 0.8 * AUDIO * sum(b[0] for b in t["blocks"])):       # shorter than half a second: an image of 144.950
                pcm, why = whole(t["blocks"])
        if why:
            self.counts[why] += 1
            return
        if shutil.disk_usage(self.folder).free < 1 << 30:
            raise OSError("less than 1 GB free on the disk")
        name, mhz, place = NET if t.get("net") else CHANNELS[c]
        when = time.localtime(t["start"])
        day = time.strftime("%Y-%m-%d", when)
        key = "%s_%s%03d_%s" % (day, time.strftime("%H%M%S", when), t["start"] % 1 * 1000, name)
        os.makedirs(os.path.join(self.folder, day), exist_ok=True)
        rel = day + "/" + key + ".wav"
        with wave.open(os.path.join(self.folder, day, key + ".wav"), "wb") as w:
            w.setparams((1, 2, FS, 0, "NONE", ""))
            w.writeframes(pcm.tobytes())
        e = {"id": key, "time": time.strftime("%Y-%m-%d %H:%M:%S", when), "channel": name, "mhz": mhz,
             "place": place, "seconds": round(len(pcm) / FS, 1), "db": dbfs(t["power"]), "file": rel,
             "wave": outline(pcm)}
        if found:
            e["pictures"] = []
            for i, (p, rgb) in enumerate(found):
                with open(picture(os.path.join(self.folder, rel), i + 1), "wb") as f:
                    f.write(sstv.png(p["w"], p["h"], rgb))
                e["pictures"].append(dict(p, time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t["start"] + p["at"]))))
                self.packets.oscar.picture(name, p, t["start"] + p["at"])
            self.counts["pictures"] += len(found)
        if t.get("ctcss"):
            e["ctcss"] = t["ctcss"]
        for k, v in (("dcs", t.get("dcs")), ("dtmf", dialled), ("carrier", seen and int(round(seen["hz"], -1)))):
            if v or v == 0:
                e[k] = v
        if t.get("tuned"):
            hz, e["tuned_sure"] = stations(t["tuned"])
            e["tuned"] = [int(round((v - self.beacon.offset()) / 10.0)) * 10 for v in hz]
        with self.lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
            self.entries.append(e)
        self.counts["saved"] += 1
        if self.on_entry:
            self.on_entry(e)


# What Whisper writes for plain noise. It counts as no words only if the recording is mostly noise.
INVENTED = re.compile("(thankyou(verymuch|somuch)?|thanks?(you)?forwatching|(we|i)llseeyou(nexttime|nextweek|later)|bye|you)+")


class Transcriber:
    """Runs tools/transcribe.py on every recording, newest first, at low priority.
    The result is kept beside the WAV file: same name, .json. One CPU thread, and
    it rests as long as it works: this PC overheated and shut down on 2026-12-24
    with Whisper on three threads beside other work."""
    def __init__(self, log, home=None, found=None):
        self.watch, self.writing = mentions.terms(log.folder), threading.Lock()
        self.lessons = training.Lessons(log.folder)
        self.log, self.found = log, found                   # found(entry, text): called once for each new text
        self.home = home or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "C6472-whisper")
        self.python = os.path.join(self.home, "venv", "Scripts", "python.exe")
        self.lock, self.done, self.tries = threading.Lock(), {}, collections.Counter()
        self.ready = os.path.exists(self.python)
        if self.ready:
            threading.Thread(target=self._run, daemon=True).start()

    def get(self, key):
        """{"text", "words"}, or None while it is waiting."""
        with self.lock:
            return self.done.get(key)

    def _next(self):
        """The newest recording without a transcript: (id, path), or None."""
        with self.log.lock:
            todo = [(e["id"], os.path.join(self.log.folder, e["file"])) for e in reversed(self.log.entries) if not e.get("pictures")]
        with self.lock:
            for k in set(self.done) - {t[0] for t in todo}:     # deleted recordings
                del self.done[k]
            todo = [t for t in todo if t[0] not in self.done]
        job = None
        for key, wav in todo:                               # all of them: older texts show at once
            try:
                with open(wav[:-4] + ".json", encoding="utf-8") as f:
                    t = json.load(f)
                if "edited" in t and key not in self.lessons.pairs:         # corrected before copies were kept
                    self.lessons.keep(key, wav, t["first"]["text"], t["text"])
                self._keep(key, {k: t[k] for k in ("text", "words", "edited", "learned") if k in t or k in ("text", "words")})
            except (OSError, ValueError, KeyError, TypeError):
                job = job or (key, wav)
        return job

    def _keep(self, key, t):
        own = [x for c in CHANNELS if key.endswith("_" + c[0]) for x in mentions.CALL.findall(c[2])]    # the repeater's
        with self.lock:
            self.done[key] = d = dict(t, hits=mentions.hits(t["words"], self.watch), calls=mentions.callsigns(t["words"], own, "_RV" in key))
        m = re.fullmatch(r"(\d{4}-\d\d-\d\d)_(\d\d)(\d\d)(\d\d)\d{3}_(.+)", key)
        if m and interference.direct(m[5]):
            self.log.known.heard("%s %s:%s:%s" % m.group(1, 2, 3, 4), m[5], {c[0] for c in d["calls"]})

    def _wordless(self, key, t):
        """Deletes a recording in which no words were recognised, by the user's choice. Not where
        pictures are sent: a picture that was missed has no words either. Nor in the net, nor on the inputs of repeaters. True if it is gone."""
        said = "".join(c for w in t["words"] for c in w[2].lower() if c.isalnum())
        if said and not (t.get("hiss", 0) > 0.3 and INVENTED.fullmatch(said)):
            return False
        with self.log.lock:
            if any(e["id"] == key and e["channel"] in {CHANNELS[i][0] for i in PICTURES} | {NET[0]} | INPUTS for e in self.log.entries):
                return False
        return self._drop(key)

    def _drop(self, key):
        for wait in (1, 2, 4, 0):                           # it may be playing just now
            if self.log.remove(lambda e: e["id"] == key):
                return True
            time.sleep(wait)
        return False

    def edit(self, key, text):
        """The user's correction, or with None the first text again. The first text stays
        in the file, under "first". The recording is copied for training. Without any word left
        it is deleted with its copy, by the user's choice, but not where pictures are sent.
        Returns an error, or None. Nothing is emailed."""
        with self.log.lock:
            e = next((e for e in self.log.entries if e["id"] == key), None)
        if not e:
            return "This recording is no longer there."
        path = os.path.join(self.log.folder, e["file"])[:-4] + ".json"
        if text is not None and not any(c.isalnum() for c in text):
            if e.get("channel") in {CHANNELS[i][0] for i in PICTURES}:
                return "Recordings of this channel are kept: they may hold a picture."
            with self.writing:
                if not self._drop(key):
                    return "It could not be deleted. Is it being played?"
                self.lessons.keep(key, None, None, None)
            return None
        with self.writing:
            try:
                with open(path, encoding="utf-8") as f:
                    t = json.load(f)
                first = t.get("first") or {"text": t["text"], "words": t["words"]}
                if text is None:
                    t = first
                else:
                    words = mentions.retime(first["words"], text)
                    t = {"text": " ".join(w[2] for w in words), "words": words, "edited": int(time.time() * 1000), "first": first}
                with open(path + ".new", "w", encoding="utf-8") as f:
                    json.dump(t, f, ensure_ascii=False)
                os.replace(path + ".new", path)
                self.lessons.keep(key, path[:-5] + ".wav", first["text"], None if text is None else t["text"])
            except (OSError, ValueError, KeyError, TypeError):
                return "There is no text to correct yet, or it could not be saved."
        self._keep(key, {k: v for k, v in t.items() if k != "first"})
        return None

    def mentioned(self):
        """The recordings in which somebody mentions a term of the watch list."""
        with self.lock:
            return {k for k, t in self.done.items() if t["hits"]}

    def _run(self):
        p = None
        while True:
            job = self._next()
            if not job:
                time.sleep(2)
                continue
            key, wav = job
            try:
                if p is None or p.poll() is not None:
                    p = subprocess.Popen([self.python, os.path.join(L.ROOT, "tools", "transcribe.py"),
                                          os.path.join(self.home, "small.en"), os.path.join(self.lessons.folder, "words.json")], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                         | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0))
                    if not p.stdout.readline():
                        raise OSError("the transcriber did not start")
                began = time.monotonic()
                p.stdin.write(wav + "\n")
                p.stdin.flush()
                t = json.loads(p.stdout.readline() or "{}")
                if "words" not in t:
                    raise OSError(t.get("error", "the transcriber stopped"))
                if self._wordless(key, t):
                    time.sleep(min(120, time.monotonic() - began))
                    continue
                t.pop("hiss", None)
                t = self.lessons.improve(t)
                with open(wav[:-4] + ".json", "w", encoding="utf-8") as f:
                    json.dump(t, f, ensure_ascii=False)
                self._keep(key, {k: v for k, v in t.items() if k != "first"})
                if self.found:
                    with self.log.lock:
                        e = next((e for e in self.log.entries if e["id"] == key), None)
                    if e:
                        self.found(e, t)
                time.sleep(min(120, time.monotonic() - began))
            except (OSError, ValueError) as e:
                self.tries[key] += 1
                print("Could not transcribe %s: %s" % (key, e), file=sys.stderr)
                if self.tries[key] >= 3:                # not again until a restart
                    self._keep(key, {"text": "", "words": [], "failed": True})
                time.sleep(5)


class Slip:
    """Notices when the dongle has lost an odd number of bytes, so that I and Q
    are swapped: from the DSP's count of blocks where signals had a mirrored twin
    and blocks where they had none (g_mon_slip in src/monitor.h)."""
    def __init__(self):
        self.old, self.bad, self.seen = 0, 0, (0, 0)

    def add(self, word):
        """Returns True when the stream has to move by one byte."""
        twin = (word - self.old) & 0xFFFF
        fine = ((word >> 16) - (self.old >> 16)) & 0xFFFF
        self.old = word
        self.seen = (twin, fine)
        # 9 blocks between two looks. A slip shows in all of them while a signal lasts;
        # the 2 less let single ones, from the edges of an overload, expire.
        self.bad = max(0, self.bad + twin - 2 * fine - 2)
        if self.bad < 6:
            return False
        self.bad = 0
        return True


class Load:
    """Percent of its time that each core was busy in the last minute, from the DSP's counts of
    1024 cycles. These begin again at 0 after 7037 s of work, 3 hours for core 0; the
    difference over a minute stays right."""
    LAST = 60                                           # s; 4 periods of FT8

    def __init__(self):
        self.old = collections.deque()                  # (second, counts)

    def add(self, sec, counts):
        old = self.old
        old.append((sec, counts))
        while sec - old[1 if len(old) > 1 else 0][0] >= self.LAST:
            old.popleft()
        t, first = old[0]
        return [round(((b - a) & 0xFFFFFFFF) * 1024 / 6.25e6 / max(sec - t, 1e-9), 1) for a, b in zip(first, counts)]


class Monitor:
    """Dongle to DSP to Log. run() works until stop() or an error, or until the net
    begins or ends: then it has to be called again."""
    def __init__(self, log, gain=36.0):
        self.log, self.gain = log, gain
        self.halt, self.net = threading.Event(), False
        self.levels, self.stats = [], {}
        self.skip = self.slips = 0                      # bytes to leave out; times done

    def stop(self):
        self.halt.set()

    def run(self, link=None, seconds=0, tries=20):
        self.net = self.log.net = net_on()
        r, late = Radio(link or L.UdpLink(), self.net), 0
        r.open(tries)
        self.log.gate = SsbGate()
        self.log.activity.reset()
        cmd = [L.find_rtl(), "-f", str(int(round(CENTRE * 1e6))), "-s", str(RATE), "-g", str(self.gain), "-"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 18,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                             | getattr(subprocess, "HIGH_PRIORITY_CLASS", 0))      # it must not wait
        said = collections.deque(maxlen=12)
        threading.Thread(target=lambda: [said.append(x.decode(errors="replace").strip())
                                         for x in p.stderr], daemon=True).start()
        q, lost = queue.Queue(9000), [0]                # 2.5 s; the dongle cannot wait

        clock, came = SlotClock(), [0]

        def reader():
            while True:
                if self.skip:
                    p.stdout.read(self.skip)
                    self.skip = 0
                b = p.stdout.read(CHUNK)
                if len(b) < CHUNK:
                    q.put(None)
                    return
                try:
                    q.put_nowait(b)
                    came[0] += CHUNK // 2
                    clock.add(came[0], time.time())
                except queue.Full:
                    lost[0] += 1
        threading.Thread(target=reader, daemon=True).start()
        c1, c2, c3, c4, c5 = dict(r.core1), dict(r.core2), dict(r.core3), dict(r.core4), dict(r.core5)
        c3c, c5b = dict(r.core3c), dict(r.core5b)

        def since(now, then, k):
            return (now.get(k, 0) - then.get(k, 0)) & 0xFFFFFFFF
        t0, clip, looked, load = None, 0, 0, Load()
        slip, self.slips, wait, why = Slip(), 0, 0, collections.deque(maxlen=10)    # why: to look into false ones
        try:
            while not self.halt.is_set():
                try:
                    b = q.get(timeout=10)
                except queue.Empty:
                    raise RuntimeError("The dongle stopped sending samples.")
                if b is None:
                    raise RuntimeError("The dongle stopped. Is another program using it? " + " / ".join(list(said)[-3:]))
                t0 = t0 or time.monotonic()
                r.data(b)
                if r.seq % 64 == 0:
                    clip += b.count(0) + b.count(255)
                    looked += len(b)
                if r.seq % 200 == 0:                    # every 56 ms
                    r._drain(r.WINDOW)
                    for a in r.fetch_audio():
                        self.log.add(*a)
                    for n, x in r.slow:
                        if clock.old is not None:       # else its time is not known well yet
                            self.log.beacon.add(n, x, clock.start())
                    r.slow.clear()
                    for v in r.keyups():
                        self.log.keyup(*v)
                    for v in r.tones():
                        self.log.tone(*v)
                    new, now = r.spectra(), time.time()
                    for c, n, spec in new:
                        self.log.weak.add(c, n, spec, self.log.activity.power, self.log.beacon.offset(), now)
                    self.log.weak.tick([CHANNELS[c][0] for c in self.log.open], now)
                    self.log.tick(int(r.status.next * 7 / 640) - 4)
                if r.seq % 800 == 0:
                    r.ask(7, 0, r.session)
                    if slip.add(r.slip) and r.seq > wait:
                        self.skip, self.slips = 1, self.slips + 1
                        why.append([time.strftime("%H:%M:%S"), slip.seen, sorted(((dbfs(p), round(CENTRE + ((b + 96) % STEPS - 96) * STEP, 4))
                                                                                 for b, p in enumerate(self.log.activity.power) if b), reverse=True)[:4]])
                        wait = r.seq + q.qsize() + 1600     # what is on its way is still wrong
                    self.log.activity.add(r.band())
                    for f, _, ch in r.packets():
                        if ch == IDENT:
                            self.log.qpsk.ident(f)
                        else:
                            self.log.packets.add(f, ch)
                    phase = clock.phase()
                    if phase is not None:
                        r.ask(10, phase, r.session)
                    off = self.log.beacon.offset()
                    for m in r.ft8():
                        m["hz"] = round(m["hz"] - off)
                        self.log.ft8.add(m, clock.start())
                    for m in r.msk():
                        m["hz"] = round(m["hz"] - off)
                        self.log.msk.add(m, clock.start())
                    for m in r.wspr():
                        m["hz"] = round(m["hz"] - off, 1)
                        self.log.wspr.add(m, clock.start())
                    for m in r.cw():
                        m["hz"] = round(m["hz"] - off)
                        if is_morse(m):
                            self.log.cw.add(m, clock.start())
                        else:
                            self.log.counts["not_cw"] += 1
                    for m in r.qpsk():
                        self.log.qpsk.add(m, clock.start())
                    r.ssb()
                    self.levels = [(dbfs(v[0]), v[2]) for v in r.levels[:len(CHANNELS)]]
                    self.levels[SSB] = (self.log.gate.db, self.log.gate.hang > 0)
                    sec = r.seq * 672.0 / RATE
                    busy = [r.status.kcycles] + [c.get("busy", 0) for c in (r.core1, r.core2, r.core3, r.core4, r.core5)]
                    busy[3] += r.core3b.get("busy", 0) + r.core3c.get("busy", 0)
                    busy[5] += r.core5b.get("busy", 0)
                    busy = load.add(sec, busy)
                    self.stats = {"seconds": round(sec), "load": busy[0], "loads": busy[1:],
                                  "ssb": {"lost": since(r.core4, c4, "lost"), "late": r.core4.get("late", 0)},
                                  "ft8": {"slots": since(r.core2, c2, "slots"), "lost": since(r.core2, c2, "lost"),
                                          "late": since(r.core2, c2, "late"), "work": round(r.core2.get("work", 0) * 1024 / 625e6, 2)},
                                  "cw": {"lost": since(r.core3, c3, "lost"), "carriers": since(r.core3, c3, "carriers")},
                                  "msk": {"lost": since(r.core3c, c3c, "lost")},
                                  "wspr": dict({k: since(r.core5b, c5b, k) for k in ("lost", "periods", "late")}, tried=r.core5b.get("tried", 0)),
                                  "qpsk": {k: since(r.core5, c5, k) for k in ("lost", "syncs", "bad", "messages")},
                                  "lost": lost[0], "resent": r.resent, "missed": r.missed, "slips": self.slips, "slip_why": list(why),
                                  "clipped": round(100.0 * clip / max(1, looked), 2)}
                    if seconds and sec >= seconds:
                        break
                    if net_on() != self.net:            # never in a picture; 2 minutes for others to end
                        late += 1
                        if not self.log.open or late > 536 and not PICTURES & set(self.log.open):
                            break
        finally:
            p.terminate()
            try:
                p.wait(5)                               # the dongle is free again
            except subprocess.TimeoutExpired:
                pass
            self.log.finish()
            self.log.activity.save()
            self.levels = []


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--gain", type=float, default=36)
    a.add_argument("--seconds", type=float, default=0)
    o = a.parse_args()
    lg = Log(on_entry=lambda e: print("%(time)s  %(channel)-5s %(mhz).4f MHz  %(seconds)5.1f s  %(db)6.1f dB  %(file)s" % e, flush=True))
    m = Monitor(lg, o.gain)
    print("Listening on %d channels. Recordings go to %s. Ctrl+C stops." % (len(CHANNELS), FOLDER), flush=True)
    try:
        while True:
            m.run(seconds=o.seconds)
            if o.seconds:
                break
    except KeyboardInterrupt:
        pass
    except RuntimeError as e:
        sys.exit(str(e))
    print(m.stats, dict(lg.counts))
