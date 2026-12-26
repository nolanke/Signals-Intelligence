"""Reports the FT8 and MSK144 stations heard to PSK Reporter (https://pskreporter.info), as
https://pskreporter.info/pskdev.html describes: UDP to report.pskreporter.info,
port 4739, at most one packet in 5 minutes, a callsign once an hour.

Off unless station.json is in the recordings folder (%LOCALAPPDATA%\\C6472-radio):
  {"callsign": "...", "locator": "...", "pskreporter": true}
What is sent, and becomes public: that callsign and locator, the name of this
program, and for each station heard its callsign, locator, frequency, strength
and time. Only messages decoded off the air are reported."""
import json, os, random, re, socket, struct, sys, threading, time

HOST = ("report.pskreporter.info", 4739)
SOFTWARE = "C6472 2m monitor 1.0"
EVERY, AGAIN = 300, 3600                                # s: between packets, for one callsign
CALL = re.compile(r"(?=.*[A-Z])(?=.*[0-9])([A-Z0-9]{1,4}/)?[A-Z0-9]{1,2}[0-9][A-Z0-9]{0,3}[A-Z](/[A-Z0-9]{1,4})?$")
GRID = re.compile(r"(?!RR73$)[A-R]{2}[0-9]{2}([A-X]{2})?$", re.I)     # RR73 ends a contact

# Record formats, from the page above: receiver (callsign, locator, software) and
# sender (callsign, frequency, sNR, mode, informationSource, locator, time).
_own = lambda n, size: struct.pack(">HHI", 0x8000 | n, size, 30351)
RECEIVER = struct.pack(">HHHHH", 3, 0x24, 0x9992, 3, 1) + _own(2, 0xFFFF) + _own(4, 0xFFFF) + _own(8, 0xFFFF) + b"\0\0"
SENDER = (struct.pack(">HHHH", 2, 0x3C, 0x9993, 7) + _own(1, 0xFFFF) + _own(5, 4) + _own(6, 1) + _own(10, 0xFFFF)
          + _own(11, 1) + _own(3, 0xFFFF) + struct.pack(">HH", 150, 4))


def _text(s):
    b = s.encode("ascii", "replace")[:254]
    return bytes([len(b)]) + b


def _block(kind, data):
    data += b"\0" * (-len(data) % 4)
    return struct.pack(">HH", kind, len(data) + 4) + data


def receiver(callsign, locator, software):
    return _block(0x9992, _text(callsign) + _text(locator) + _text(software))


def record(s, test=False):
    return (_text(s["call"]) + struct.pack(">Ib", s["hz"], max(-128, min(127, s["snr"]))) + _text(s.get("mode", "FT8"))
            + bytes([0x81 if test else 1]) + _text(s["grid"]) + struct.pack(">I", s["time"]))


def packet(station, spots, number, ident, formats=True, now=None, test=False):
    """number: reports sent before this packet; ident: the same for the whole session."""
    body = ((RECEIVER + SENDER if formats else b"") + receiver(station["callsign"], station["locator"], SOFTWARE)
            + _block(0x9993, b"".join(record(s, test) for s in spots)))
    return struct.pack(">HHIII", 10, 16 + len(body), int(now or time.time()), number & 0xFFFFFFFF, ident) + body


def station(folder):
    """The settings, or None if reporting is off."""
    try:
        with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
            s = json.load(f)
        s = {"callsign": s["callsign"].strip().upper(), "locator": s["locator"].strip(), "on": s.get("pskreporter") is True}
        if s["on"] and CALL.match(s["callsign"]) and GRID.match(s["locator"]):
            return s
        if s["on"]:
            print("station.json: the callsign or locator is not valid; nothing is reported", file=sys.stderr)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        print("station.json cannot be used: %r" % e, file=sys.stderr)
    return None


class Reporter:
    """add() what was heard; a thread sends it, as looking up the address can take long."""
    def __init__(self, station, send=None):
        self.station, self.lock = station, threading.Lock()
        self.wait, self.told = [], {}                   # not sent yet; callsign: (time, locator)
        self.sent, self.last, self.error, self.packets = 0, None, None, 0
        self.ident, self.socket = random.getrandbits(32), None
        self.send = send or self._send
        if station and not send:
            threading.Thread(target=self._run, daemon=True).start()

    def add(self, call, grid, hz, snr, at, mode="FT8"):
        """A station heard at `at` (seconds since 1970) on hz. Returns True if it will be sent."""
        # <CALL>: known only by its hash, which can belong to another one
        if not self.station or not CALL.match(call) or call == self.station["callsign"]:
            return False
        grid = grid if GRID.match(grid) else ""
        key = (call, mode)
        with self.lock:
            when, known = self.told.get(key, (0, ""))
            wait = next((s for s in self.wait if (s["call"], s["mode"]) == key), None)
            if wait:                                    # not sent yet: complete it
                wait["grid"] = wait["grid"] or grid
                self.told[key] = (when, wait["grid"])
                return False
            if at - when < (EVERY if grid and not known else AGAIN):
                return False
            self.told[key] = (at, grid or known)
            self.wait.append({"call": call, "grid": grid or known, "hz": int(hz), "snr": int(snr), "time": int(at), "mode": mode})
        return True

    def _send(self, data):
        if not self.socket:                             # one source port for the whole session
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.sendto(data, HOST)

    def flush(self):
        with self.lock:
            now, self.wait = self.wait[:40], self.wait[40:]
        if not now:
            return
        try:
            self.send(packet(self.station, now, self.sent, self.ident))     # formats each time: few and small packets
        except OSError as e:
            self.error = str(e)
            with self.lock:                             # try again, unless it gets old
                self.wait = [s for s in now if time.time() - s["time"] < 3600] + self.wait
            return
        self.sent, self.packets, self.last, self.error = self.sent + len(now), self.packets + 1, time.strftime("%H:%M"), None

    def _run(self):
        while True:
            time.sleep(EVERY + random.uniform(5, 40))   # not in step with everybody else
            self.flush()

    def state(self):
        return self.station and {"callsign": self.station["callsign"], "locator": self.station["locator"], "sent": self.sent,
                                 "waiting": len(self.wait), "last": self.last, "error": self.error}
