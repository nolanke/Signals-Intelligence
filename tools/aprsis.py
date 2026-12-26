"""Passes APRS packets heard off the air on to APRS-IS, the network behind aprs.fi and other
maps. Receive only: nothing goes from the internet to the radio.

Off unless station.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio) has
  "aprsis": {"callsign": "...-10", "passcode": ..., "lat": ..., "lon": ...}
lat and lon may be left out; with them the gateway is a mark on the map, every 30 minutes.
What is sent, and becomes public: the packets as heard, that callsign and that position.

Rules: http://www.aprs-is.net/IGateDetails.aspx (what must not be passed on) and
http://www.aprs-is.net/q.aspx (qAO: a gateway that only receives)."""
import json, os, queue, re, socket, sys, threading, time

import packetmap

SERVER = "euro.aprs2.net", 14580                        # asks for no traffic; what comes is thrown away
OLD, QUIET, EVERY = 30, 120, 1800                       # s: later than this is wrong on a map; the server says something every 20; own mark
CALL = re.compile(r"[A-Z0-9]{3,6}(-([1-9]|1[0-5]))?$")
NOT = {"TCPIP", "TCPXX", "NOGATE", "RFONLY"}


def line(f, gate):
    """An AX.25 frame without FCS as APRS-IS wants it, in bytes. None: must not be passed on."""
    n = 0
    while 7 * n + 6 < len(f) and not f[7 * n + 6] & 1:
        n += 1
    at = 7 * (n + 1)
    if n < 1 or n > 9 or f[at:at + 2] != b"\x03\xf0":       # UI, no layer 3
        return None
    a = [f[7 * i:7 * i + 7] for i in range(n + 1)]
    names = [packetmap.call(v) for v in a]
    if not all(packetmap.CALL.match(c) for c in names) or NOT & {c.split("-")[0] for c in names[2:]}:
        return None
    if names[1].split("-")[0] == gate.split("-")[0]:
        return None
    info = re.split(b"[\r\n]", f[at + 2:], maxsplit=1)[0]
    if not info or info[:1] in (b"?", b"}") or b"\0" in info:   # a query; a packet out of another network
        return None
    used = max([i for i, v in enumerate(a) if i > 1 and v[6] & 0x80], default=0)    # * is for the last that repeated it
    via = "".join("," + c + ("*" if i == used else "") for i, c in enumerate(names) if i > 1)
    out = ("%s>%s%s,qAO,%s:" % (names[1], names[0], via, gate)).encode() + info
    return out if len(out) <= 510 else None


def place(lat, lon):
    """In degrees and minutes, with the symbol of a receive only gateway."""
    def part(v, digits, sign):
        m = round(abs(v) * 6000)
        return "%0*d%05.2f%s" % (digits, m // 6000, m % 6000 / 100, sign[v < 0])
    return part(lat, 2, "NS") + "R" + part(lon, 3, "EW") + "&"


def station(folder):
    """What station.json says about it, or None if it is off."""
    try:
        with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
            s = json.load(f).get("aprsis")
        if not s:
            return None
        s = {"callsign": s["callsign"].strip().upper(), "passcode": int(s["passcode"]), "lat": s.get("lat"), "lon": s.get("lon")}
        if CALL.match(s["callsign"]) and s["passcode"] >= 0 and (s["lat"] is None or abs(s["lat"]) <= 90 and abs(s["lon"]) <= 180):
            return s
        print("station.json: aprsis is not valid; no packets are passed on", file=sys.stderr)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        print("station.json cannot be used for aprsis: %s" % type(e).__name__, file=sys.stderr)
    return None


class Gate:
    """add() what was heard; a thread keeps the connection and sends."""
    def __init__(self, s, server=SERVER):
        self.s, self.server, self.q = s, server, queue.Queue(200)
        self.sent, self.last, self.error, self.on = 0, None, None, False
        if s:
            threading.Thread(target=self._run, daemon=True).start()

    def add(self, frame, at):
        """at: when it was heard, seconds since 1970."""
        b = self.s and line(bytes(frame), self.s["callsign"])
        if not b:
            return False
        try:
            self.q.put_nowait((at, b))
        except queue.Full:
            return False
        return True

    def _run(self):
        pause = 15
        while True:
            t = time.monotonic()
            try:
                self._session()
            except (OSError, ValueError) as e:
                self.error = str(e) or type(e).__name__
            self.on = False
            pause = 15 if time.monotonic() - t > 600 else min(600, pause * 2)
            time.sleep(pause)

    def _session(self):
        """One connection, until it fails."""
        s = self.s
        with socket.create_connection(self.server, 20) as c:
            c.sendall(("user %s pass %d vers C6472-2m-monitor 1.0\r\n" % (s["callsign"], s["passcode"])).encode())
            c.settimeout(1)
            heard, mark, rest = time.monotonic(), None, b""
            while True:
                try:
                    b = c.recv(4096)
                    if not b:
                        raise OSError("the APRS-IS server closed the connection")
                    heard = time.monotonic()
                    *lines, rest = (rest + b).split(b"\n")
                    rest = rest[-1000:]
                    for x in lines:
                        m = re.match(rb"# logresp \S+ (\w+)", x)
                        if m and m.group(1) != b"verified":
                            raise OSError("APRS-IS does not accept the passcode")
                        if m:
                            self.on, self.error = True, None
                except TimeoutError:
                    pass
                if time.monotonic() - heard > QUIET:
                    raise OSError("the APRS-IS server is silent")
                if not self.on:
                    continue
                if s["lat"] is not None and (mark is None or time.monotonic() - mark > EVERY):
                    c.sendall(("%s>APZ472,TCPIP*:!%s2 m receive-only gateway\r\n" % (s["callsign"], place(s["lat"], s["lon"]))).encode())
                    mark = time.monotonic()
                while not self.q.empty():
                    at, b = self.q.get()
                    if time.time() - at < OLD:
                        c.sendall(b + b"\r\n")
                        self.sent, self.last = self.sent + 1, time.strftime("%H:%M")

    def state(self):
        return self.s and {"callsign": self.s["callsign"], "sent": self.sent, "last": self.last, "on": self.on, "error": self.error}
