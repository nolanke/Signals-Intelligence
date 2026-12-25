"""Reads AX.25 frames, and reports those heard on 144.950 MHz to the packet network map of the
Online Amateur Radio Community, https://node-api.packet.oarc.uk (source:
github.com/M0LTE/node-api; format: its Packet_Network_Monitoring_Project_v0.8a.txt).

Off unless station.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio) has
  "callsign": "...", "packetmap": true
What is sent, and becomes public: that callsign, and for each packet its time, the two stations,
kind, sequence numbers and length, and for NET/ROM the stations inside. Not its text, and not
our locator. Only packets decoded off the air with the right check sum are reported."""
import json, os, re, sys, threading, time, urllib.request

URL = "https://node-api.packet.oarc.uk/api/ingest/batch"
EVERY, MOST, OLD = 10, 50, 1800                         # s between posts; packets in one; s, then not sent any more
CALL = re.compile(r"[A-Z0-9]{1,6}(-([1-9]|1[0-5]))?$")
U = {0x2F: "C", 0x6F: "SABME", 0x43: "D", 0x0F: "DM", 0x63: "UA", 0x87: "FRMR", 0x03: "UI", 0xAF: "XID", 0xE3: "TEST"}
L4 = {1: "CONN REQ", 2: "CONN ACK", 3: "DISC REQ", 4: "DISC ACK", 5: "INFO", 6: "INFO ACK"}
PTCL = {0xF0: "DATA", 0xCC: "IP", 0xCD: "ARP", 0xCE: "FLEXNET", 0x08: "SEG"}


def call(b):
    s = "".join(chr(c >> 1) for c in b[:6]).strip()
    return s + ("-%d" % (b[6] >> 1 & 15) if b[6] >> 1 & 15 else "")


def readable(b):
    return "".join(chr(c) if 32 <= c < 127 else " " if c in (10, 13) else "\u00b7" for c in b).strip()


def netrom(b):
    """The stations and kind of a NET/ROM frame, in the words of the map. {}: something else."""
    if len(b) < 20 or b[0] == 0xFF or not b[14]:
        return {}
    d = {"l3type": "NetRom", "l3src": call(b), "l3dst": call(b[7:]), "ttl": b[14]}
    kind, here, there = L4.get(b[19] & 15), b[15] << 8 | b[16], b[17] << 8 | b[18]
    if not kind or not CALL.match(d["l3src"]) or not CALL.match(d["l3dst"]):
        return {}
    if kind == "CONN REQ":
        if len(b) < 35 or not CALL.match(call(b[21:])) or not CALL.match(call(b[28:])):
            return {}
        d.update(l4type=kind, fromCct=here, window=b[20], srcUser=call(b[21:]), srcNode=call(b[28:]))
    elif kind == "CONN ACK":
        d.update(l4type="CONN NAK" if b[19] & 0x80 else kind, toCct=here)
        if d["l4type"] == kind:
            d.update(fromCct=there, accWin=b[20] if len(b) > 20 else 0)
    else:
        d.update(l4type=kind, toCct=here)
        if kind == "INFO":
            d.update(txSeq=b[17], rxSeq=b[18], payLen=len(b) - 20)
        elif kind == "INFO ACK":
            d.update(rxSeq=b[18])
    return d


def trace(f):
    """What the map wants to know of an AX.25 frame without FCS, and a line to read. None: not a frame."""
    n = 0
    while 7 * n + 6 < len(f) and not f[7 * n + 6] & 1:
        n += 1
    at = 7 * (n + 1)
    if n < 1 or n > 9 or len(f) <= at:
        return None
    a, c = [f[7 * i:7 * i + 7] for i in range(n + 1)], f[at]
    d = {"srce": call(a[1]), "dest": call(a[0]), "ctrl": c, "modulo": 8,
         "cr": {(1, 0): "C", (0, 1): "R"}.get((a[0][6] >> 7, a[1][6] >> 7), "V1")}
    if not all(CALL.match(call(v)) for v in a):
        return None
    if n > 1:
        d["digis"] = [dict({"call": call(v)}, **({"rptd": True} if v[6] >> 7 else {})) for v in a[2:]]
    kind = "I" if not c & 1 else ("RR", "RNR", "REJ", "SREJ")[c >> 2 & 3] if c & 3 == 1 else U.get(c & 0xEF, "?")
    d["l2Type"], line, info = kind, "", b""
    if c & 3 != 3:
        d["rseq"] = c >> 5
    if kind == "I":
        d["tseq"] = c >> 1 & 7
    if c & 16:
        d["pf"] = "F" if d["cr"] == "R" else "P"
    if kind in ("I", "UI") and len(f) > at + 1:
        pid, info = f[at + 1], f[at + 2:]
        d.update(pid=pid, ilen=len(info))
        if pid == 0xCF:
            inner = netrom(info)
            if inner:
                d.update(inner, ptcl="NET/ROM")
                line = "NET/ROM %(l3src)s to %(l3dst)s, %(l4type)s" % inner
                if inner["l4type"] == "INFO" and len(info) > 20:
                    line += ": " + readable(info[20:])
            elif kind == "UI" and info[:1] == b"\xff":
                line = "NET/ROM list of nodes from %s: %d" % (readable(info[1:7]), max(0, len(info) - 7) // 21)
            else:
                line = "NET/ROM, %d bytes" % len(info)
        else:
            if pid in PTCL:
                d["ptcl"] = PTCL[pid]
            line = readable(info) if pid == 0xF0 else "%s, %d bytes" % (PTCL.get(pid, "Protocol %d" % pid), len(info))
    return d, line


def station(folder):
    """The callsign to report as, or None if reporting is off."""
    try:
        with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
            s = json.load(f)
        if s.get("packetmap") is not True:
            return None
        if CALL.match(s["callsign"].strip().upper()):
            return s["callsign"].strip().upper()
        print("station.json: the callsign is not valid; no packets are reported", file=sys.stderr)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        print("station.json cannot be used: %r" % e, file=sys.stderr)
    return None


class Reporter:
    """add() what was heard; a thread sends it."""
    def __init__(self, callsign, send=None):
        self.callsign, self.lock, self.wait = callsign, threading.Lock(), []
        self.sent, self.last, self.error = 0, None, None
        self.send = send or self._send
        if callsign and not send:
            threading.Thread(target=self._run, daemon=True).start()

    def add(self, d, mhz, at):
        """d: from trace(). at: seconds since 1970."""
        if not self.callsign or d["srce"].split("-")[0] == self.callsign.split("-")[0]:
            return False
        with self.lock:
            self.wait.append(dict({"@type": "L2Trace", "reportFrom": self.callsign, "time": int(at), "port": "%.3f" % mhz,
                                   "dirn": "rcvd", "isRF": True}, **d))
        return True

    def _send(self, body):
        """Returns how many were taken."""
        q = urllib.request.Request(URL, body, {"Content-Type": "application/json", "User-Agent": "C6472-2m-monitor/1.0"})
        with urllib.request.urlopen(q, timeout=20) as r:
            a = json.loads(r.read(100000))
        if a.get("errors"):
            print("Packet map: %s" % str(a["errors"])[:500], file=sys.stderr)
        return a.get("successCount", 0), a.get("failureCount", 0)

    def flush(self):
        with self.lock:
            now, self.wait = self.wait[:MOST], self.wait[MOST:]
        if not now:
            return
        try:
            good, bad = self.send(json.dumps(now).encode())
        except (OSError, ValueError, AttributeError) as e:
            self.error = str(e)
            # 4xx: the same again would be refused again
            if not 400 <= getattr(e, "code", 0) < 500 or getattr(e, "code", 0) == 429:
                with self.lock:
                    self.wait = [d for d in now if time.time() - d["time"] < OLD] + self.wait
            return
        self.sent, self.last = self.sent + good, time.strftime("%H:%M")
        self.error = "%d refused" % bad if bad else None

    def _run(self):
        pause = EVERY
        while True:
            time.sleep(pause)
            self.flush()
            pause = min(600, pause * 2) if self.error else EVERY

    def state(self):
        return self.callsign and {"callsign": self.callsign, "sent": self.sent, "waiting": len(self.wait),
                                  "last": self.last, "error": self.error}
