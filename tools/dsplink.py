"""APRS over Ethernet: sends radio samples to the DSP board, prints its frames.

  py -3.13 tools/dsplink.py hello            is the board's program answering?
  py -3.13 tools/dsplink.py replay           send build/iq.bin, compare the frames
                                             with tests/aprs_expected.txt
  py -3.13 tools/dsplink.py live [--mhz 144.8] [--gain 30] [--seconds 0] [--save F]
                                             RTL-SDR dongle, until Ctrl+C

Load the DSP program first (debug/run_net.js). Set RTL_SDR to rtl_sdr.exe if it
is not found. Protocol: src/netapp.h. Needs only the standard library.
"""
import argparse, collections, glob, os, queue, random, select, shutil, socket, struct
import subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAGIC = 0x31505344
BOARD = ("192.168.2.100", 6472)
CHUNK = 704 * 2                # bytes of 8-bit I/Q per packet (src/ddc.h DDC_MAX)
RATE, OFFSET = 1250000, 312500
Status = collections.namedtuple("Status", "next frames session samples crc_errors h_iq "
                                "h_audio h_soft kcycles rx rx_bad rx_restart")


class UdpLink:
    def __init__(self, addr=BOARD):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.s.connect(addr)

    def send(self, b):
        try:
            self.s.send(b)                          # blocking: waits for buffer space
        except ConnectionResetError:
            pass                                    # an earlier packet was refused

    def recv(self, timeout):
        """One datagram, or None."""
        try:
            if select.select([self.s], [], [], timeout)[0]:
                return self.s.recv(2048)
        except ConnectionResetError:
            pass
        return None


class Client:
    WINDOW = 48                # packets on the way; the DSP has 64 buffers

    def __init__(self, link, on_frame=None):
        self.link, self.on_frame = link, on_frame
        self.status, self.seen, self.resent = None, 0, 0
        self.pending = collections.deque()          # (sequence, packet)
        self.seq = self.session = 0
        self.gap = False                            # the DSP reported a missing packet
        self.last_resend = 0.0

    def _msg(self, kind, a, b, data=b""):
        return struct.pack("<4I", MAGIC, kind, a, b) + data

    def _take(self, d):
        """Handle one answer. Returns its type, or None."""
        if not d or len(d) < 16 or struct.unpack_from("<I", d)[0] != MAGIC:
            return None
        kind = struct.unpack_from("<I", d, 4)[0]
        if kind == 0x84:
            i, n, at = struct.unpack_from("<3I", d, 8)
            if i == self.seen:
                self.seen += 1
                if self.on_frame:
                    self.on_frame(d[20:20 + n], at)
        elif kind not in (0x86, 0x87, 0x88, 0x89, 0x8B, 0x8C, 0x8D, 0x8F, 0x90, 0x91, 0x92, 0x93, 0x94) and len(d) >= 56:
            st = Status(*struct.unpack_from("<12I", d, 8))
            if kind != 0x80 and st.session != self.session:
                return None
            self.status = st
            moved = False
            while self.pending and self.pending[0][0] < st.next:
                self.pending.popleft()
                moved = True
            if kind == 0x82:
                self.gap = not moved
        return kind

    def ask(self, kind, a=0, b=0, tries=20):
        for _ in range(tries):
            self.link.send(self._msg(kind, a, b))
            end = time.monotonic() + 0.25
            while time.monotonic() < end:
                if self._take(self.link.recv(0.25)) == kind + 0x80:
                    return self.status
        raise SystemExit("No answer from the DSP. Is its program running (debug/run_net.js), "
                         "and does this PC have the address 192.168.2.101?")

    def start(self, mode, gain=0):
        self.session = random.getrandbits(32)
        self.pending.clear()
        self.seq = self.seen = 0
        self.ask(1, self.session, mode | gain << 8)

    def _resend(self):
        for _, p in self.pending:
            self.link.send(p)
        self.resent += len(self.pending)
        self.gap, self.last_resend = False, time.monotonic()

    def _drain(self, room):
        """Take answers until at most `room` packets are unconfirmed."""
        last, again = time.monotonic(), 0
        while True:
            before = len(self.pending)
            d = self.link.recv(0.03 if before > room else 0)
            self._take(d)
            if len(self.pending) < before:
                last, again = time.monotonic(), 0
            if self.gap and self.pending and time.monotonic() - self.last_resend > 0.003:
                self._resend()
            if d is None:
                if len(self.pending) <= room:
                    return
                if time.monotonic() - last > 0.025:     # lost: send all of them again
                    again += 1
                    if again > 80:
                        raise SystemExit("The DSP stopped answering.")
                    self._resend()
                    last = time.monotonic()

    def data(self, samples):
        if len(self.pending) >= self.WINDOW:
            self._drain(self.WINDOW - 8)
        p = self._msg(2, self.seq, self.session, samples)
        self.pending.append((self.seq, p))
        self.seq += 1
        self.link.send(p)

    def fetch(self):
        """Get the frames the DSP has found and we have not seen."""
        if self.status.frames - self.seen > 64:
            self.seen = self.status.frames - 64
        while self.seen < self.status.frames:
            self.ask(4, self.seen)

    def finish(self):
        # The DSP answers every 8th packet; sending the rest again makes it confirm.
        self._drain(0)
        st = self.ask(3, 0, self.session)
        self.fetch()
        return st


def text(f):
    """AX.25 frame as SRC>DST,VIA*:info."""
    def call(b):
        s = "".join(chr(c >> 1) for c in b[:6]).strip()
        ssid = b[6] >> 1 & 15
        return s + ("-%d" % ssid if ssid else "")
    n = 0
    while 7 * n + 6 < len(f) and not f[7 * n + 6] & 1:
        n += 1
    a = [f[7 * i:7 * i + 7] for i in range(n + 1)]
    if len(a) < 2 or len(a[-1]) < 7:
        return f.hex()
    via = "".join("," + call(b) + ("*" if b[6] & 0x80 else "") for b in a[2:])
    i = 7 * (n + 1)
    if i < len(f):
        i += 2 if f[i] & 1 == 0 or f[i] & 0xEF == 3 else 1
    info = "".join(chr(c) if 32 <= c < 127 else "<0x%02x>" % c for c in f[i:])
    return "%s>%s%s:%s" % (call(a[1]), call(a[0]), via, info)


def replay(link, iq=os.path.join(ROOT, "build", "iq.bin")):
    """Returns (ok, status). The recording is used at full link speed."""
    with open(iq, "rb") as f:
        _, n, _, gain = struct.unpack("<4I", f.read(16))
        d = f.read()
    n -= n % 3
    got = []
    c = Client(link, lambda fr, at: got.append(fr.hex()))
    k0 = c.ask(0).kcycles
    c.start(0, gain)
    t = time.monotonic()
    for i in range(0, 4 * n, 1440):
        c.data(d[i:min(i + 1440, 4 * n)])
    st = c.finish()
    t = time.monotonic() - t
    with open(os.path.join(ROOT, "tests", "aprs_expected.txt")) as f:
        want = [x.strip() for x in f if x.strip() and x[0] != "#"]
    for g in got:
        print("  " + text(bytes.fromhex(g)))
    print("%d samples in %.2f s, %d packets sent again" % (st.samples, t, c.resent))
    print("Direwolf frames found: %d of %d; extra frames: %d"
          % (sum(w in got for w in want), len(want), sum(g not in want for g in got)))
    print("CHECK audio %08x soft %08x" % (st.h_audio, st.h_soft))
    if st.kcycles != k0:
        print("DSP busy: %.1f cycles per sample, network included"
              % ((st.kcycles - k0) * 1024.0 / st.samples))
    return all(w in got for w in want) and st.samples == n, st


def find_rtl():
    c = [os.environ.get("RTL_SDR"), shutil.which("rtl_sdr")]
    c += glob.glob(os.path.expanduser("~/Downloads/RTL-SDR/x64/rtl_sdr.exe"))
    for p in c:
        if p and os.path.isfile(p):
            return p
    sys.exit("rtl_sdr.exe not found. Set RTL_SDR to its full path.")


def live(link, mhz, gain, seconds, save):
    c = Client(link, lambda fr, at: print("%s  %s" % (time.strftime("%H:%M:%S"), text(fr)), flush=True))
    c.ask(0)
    cmd = [find_rtl(), "-f", str(int(round(mhz * 1e6)) - OFFSET), "-s", str(RATE), "-g", str(gain)]
    if seconds:
        cmd += ["-n", str(int(seconds * RATE))]
    p = subprocess.Popen(cmd + ["-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    log = collections.deque(maxlen=20)
    threading.Thread(target=lambda: [log.append(x.decode(errors="replace").strip())
                                     for x in p.stderr], daemon=True).start()
    q = queue.Queue(4000)                           # about 2 s; the dongle cannot wait
    lost = [0]

    def reader():
        while True:
            b = p.stdout.read(CHUNK)
            if len(b) < CHUNK:
                q.put(None)
                return
            try:
                q.put_nowait(b)
            except queue.Full:
                lost[0] += 1
    c.start(1)
    k0, t0 = c.status.kcycles, time.monotonic()
    threading.Thread(target=reader, daemon=True).start()
    print("Listening on %.4f MHz, gain %g dB%s" % (mhz, gain, "" if seconds else ". Ctrl+C stops"), flush=True)
    out = open(save, "wb") if save else None
    first, shown, clipped, peak_n = None, t0, 0, 0
    try:
        while True:
            b = q.get(timeout=10)
            if b is None:
                break
            first = first or time.monotonic()
            if out:
                out.write(b)
            if c.seq % 64 == 0:
                clipped += b.count(0) + b.count(255)
                peak_n += len(b)
            c.data(b)
            if c.seq % 256 == 0:                    # about every 0.14 s
                c._drain(c.WINDOW)
                c.fetch()
            if time.monotonic() - shown > 30:
                shown = time.monotonic()
                print("%s  ... %.0f s received, %d frames, %d bad CRC" % (time.strftime("%H:%M:%S"),
                      c.status.samples * 32.0 / RATE, c.status.frames, c.status.crc_errors), flush=True)
    except KeyboardInterrupt:
        pass
    except queue.Empty:
        print("No samples from the dongle for 10 s.")
    finally:
        p.terminate()
        if out:
            out.close()
    if not c.seq:
        print("\n".join(log))
        sys.exit("The dongle gave no samples. Is another program using it?")
    st = c.finish()
    sec = st.samples * 32.0 / RATE
    print("%.1f s of signal in %.1f s; %d frames, %d bad CRC" % (sec, time.monotonic() - first, st.frames, st.crc_errors))
    print("Packets: %d sent, %d sent again, %d dropped on the PC. Clipped samples: %.2f%%"
          % (c.seq, c.resent, lost[0], 100.0 * clipped / max(1, peak_n)))
    print("DSP load: %.1f%% of core 0 at 625 MHz" % ((st.kcycles - k0) * 1024 / 6.25e6 / max(sec, 1e-9)))
    return st


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=["hello", "replay", "live"])
    a.add_argument("--mhz", type=float, default=144.8)
    a.add_argument("--gain", type=float, default=30)
    a.add_argument("--seconds", type=float, default=0)
    a.add_argument("--save", help="also write the raw samples to this file")
    o = a.parse_args()
    if o.what == "hello":
        print(Client(UdpLink()).ask(0, tries=8))
    elif o.what == "replay":
        sys.exit(0 if replay(UdpLink())[0] else "REPLAY FAILED")
    else:
        live(UdpLink(), o.mhz, o.gain, o.seconds, o.save)
