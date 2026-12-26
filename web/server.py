"""2 m monitoring dashboard: http://127.0.0.1:8472. This PC only, unless --lan is
given: then others on the network can look and listen, but not start or stop.

    py -3.13 web/server.py [--gain 36] [--no-start] [--lan]
    py -3.13 web/server.py --set-password       asked for on every page after a restart

Starts recording at once: RTL-SDR dongle -> DSP board over Ethernet -> WAV files
(tools/radiolog.py). If the board does not answer, its program is built and
loaded over USB, which resets the DSP. Problems are retried every 30 s."""
import argparse, ctypes, gzip, hashlib, json, os, re, shutil, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import export, isspass, mentions, opening, radiolog as R             # noqa: E402
import login as gate                                # noqa: E402

HOST, PORT = "127.0.0.1", int(os.environ.get("WEB_PORT", "8472"))
GUEST_PORT = PORT + 1                                   # this PC only; for Tailscale Funnel
CCS = os.environ.get("CCS_ROOT") or next(
    (p for p in ("C:/ti/ccs2110/ccs", "D:/ti/ccs2110/ccs") if os.path.isdir(p)),
    "C:/ti/ccs2110/ccs")
NODE = os.path.join(CCS, "ccs_base", "cloudagent", "node.exe")
LAUNCHER = os.path.join(CCS, "scripting", "launcher.mjs")

lock = threading.Lock()
radio = {"state": "off", "error": None, "monitor": None, "gain": 36.0}      # guarded by lock
log = R.Log()
PRIVATE = ("dtmf", "dcs", "carrier")                         # of a recording: not for guests
PLACES = {c[0]: c[2] for c in R.CHANNELS + [R.NET]}               # today's names, for old recordings too
texts = None                                            # a Transcriber, set at the start


class PcLoad:
    """How busy this PC's processor is, in %: the mean of the last 2 seconds or more."""
    def __init__(self):
        self.lock, self.at, self.old, self.value = threading.Lock(), 0.0, None, None

    def times(self):
        """Idle and all time so far, in 100 ns, all processors together."""
        t = [ctypes.c_uint64() for _ in range(3)]           # idle; kernel, idle too; user
        if not ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, t)):
            raise OSError
        return t[0].value, t[1].value + t[2].value

    def look(self):
        with self.lock:
            if time.monotonic() - self.at >= 2:
                try:
                    now, self.at = self.times(), time.monotonic()
                    if self.old and now[1] > self.old[1]:
                        self.value = max(0, min(100, round(100 - 100.0 * (now[0] - self.old[0]) / (now[1] - self.old[1]))))
                    self.old = now
                except (OSError, AttributeError):
                    self.value = None
            return self.value


pc = PcLoad()
exporting = threading.Lock()                            # one at a time
door = gate.Login(R.FOLDER)
guests = gate.Login(R.FOLDER, "guest", "guest", "; Secure")     # of the public address
mail = mentions.Mail(R.FOLDER)                          # sends nothing until run()
opened = opening.Openings(log.openings, lambda: (log.ft8.newest(2000), log.wspr.newest(2000), log.beacon.newest(8000), log.ft8.km), mail.note)
iss, sonate = isspass.Passes(R.FOLDER), isspass.Passes(R.FOLDER, which=isspass.SONATE)                          # downloads nothing until run()


def load_dsp():
    for cmd in ([sys.executable, os.path.join(ROOT, "build.py"), "net-dsp"],
                [NODE, LAUNCHER, os.path.join(ROOT, "debug", "run_net.js")]):
        p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, errors="replace", timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode:
            raise RuntimeError("Could not load the DSP program: " + p.stdout.strip()[-300:])
    time.sleep(1)


def on_board_network():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(R.L.BOARD)                            # sends nothing
            return s.getsockname()[0].startswith("192.168.2.")
        except OSError:
            return False


def work(m):
    """Record until stopped; after a problem, try again."""
    loaded = None
    while not m.halt.is_set():
        try:
            m.stats = {}
            if not on_board_network():
                raise RuntimeError("This PC has no 192.168.2.101 address, so it cannot reach the board (see README).")
            m.run(tries=4)
            continue
        except (Exception, SystemExit) as e:
            err = str(e) or type(e).__name__
            # No answer from the board. Do not reset it again and again.
            if isinstance(e, SystemExit) and "DSP" in err and (loaded is None or time.time() - loaded > 600):
                loaded = time.time()
                try:
                    with lock:
                        radio.update(state="starting", error=None)
                    load_dsp()
                    continue
                except Exception as e2:
                    err = str(e2)
        with lock:
            radio.update(state="starting", error=err)
        m.halt.wait(30)
    with lock:
        radio.update(state="off", error=None)


def start(gain):
    """Returns an error text, or None."""
    with lock:
        if radio["state"] != "off":
            return "already recording"
        m = R.Monitor(log, gain)
        radio.update(state="starting", error=None, monitor=m, gain=gain)
    threading.Thread(target=work, args=(m,), daemon=True).start()
    return None


def status():
    with lock:
        m, state, err, gain = radio["monitor"], radio["state"], radio["error"], radio["gain"]
    lv = m.levels if m and state != "off" else []
    if state == "starting" and lv:
        state, err = "on", None
    today = time.strftime("%Y-%m-%d")
    seen, hit = {}, texts.mentioned() if texts else set()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
    with log.lock:
        hits = sum(e["id"] in hit and e["time"] >= cut for e in log.entries)
        total = len(log.entries)
        for e in log.entries:
            c = seen.setdefault(e["channel"], {"today": 0, "last": None})
            c["today"] += e["time"].startswith(today)
            c["last"] = e["time"]
    ch = []
    for i, (name, mhz, place) in enumerate(R.CHANNELS + [R.NET]):
        if i in (R.SSB, len(R.CHANNELS)):                   # one of the two is received
            i = R.SSB if (m is not None and m.net) == (name == R.NET[0]) else len(lv)
        s = seen.get(name, {"today": 0, "last": None})
        ch.append({"name": name, "mhz": mhz, "place": place, "simplex": name != "SSB" and mhz < 145.5875, "today": s["today"], "last": s["last"],
                   "db": lv[i][0] if i < len(lv) else None, "open": bool(i < len(lv) and lv[i][1])})
    return {"state": state, "error": err, "gain": gain, "stats": m.stats if m else {},
            "counts": dict(log.counts), "folder": R.FOLDER, "keep": log.KEEP_DAYS, "total": total, "hits": hits if texts else None,       # recordings of 24 hours with a term of the watch list
            "today": sum(c["today"] for c in ch), "channels": ch}


class Server(ThreadingHTTPServer):
    allow_reuse_address = False                             # Windows would let two copies run
    daemon_threads = True
    request_queue_size = 64                                 # the page asks ten things at once; 5, the default, made Tailscale answer 502


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "web", ""
    door, public = door, False

    def log_message(self, fmt, *args):
        pass

    def peer(self):
        """The address of whoever asks. Tailscale passes requests on from this PC and
        names the real sender in a header; from others that header is not believed."""
        a, via = self.client_address[0], self.headers.get("X-Forwarded-For")
        return a if a != "127.0.0.1" or via is None else "via " + via.split(",")[-1].strip()

    def may_edit(self):
        """Texts: this PC, and the home network if there is a password."""
        return not self.public and (self.peer() == "127.0.0.1" or bool(self.door.d) and gate.home(self.peer()))

    def send(self, code, body, ctype="application/json"):
        tag = zipped = None
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
            if code == 200:                                 # asked for every second, mostly unchanged
                tag = '"%s"' % hashlib.sha256(body).hexdigest()[:20]
                if self.headers.get("If-None-Match") == tag:
                    code, body = 304, b""
        if len(body) > 1000 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body, zipped = gzip.compress(body, 5), True
        self.send_response(code)
        if tag:
            self.send_header("ETag", tag)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.end_headers()
        self.wfile.write(body)

    def send_audio(self, key):
        with log.lock:
            e = next((e for e in log.entries if e["id"] == key), None)
        try:
            with open(os.path.join(R.FOLDER, e["file"]), "rb") as f:
                d = f.read()
        except (TypeError, OSError):
            return self.send(404, {"error": "no such recording"})
        a, b, n = 0, len(d) - 1, len(d)
        m = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "")
        if m:                                               # the player seeks this way
            a, b = int(m.group(1)), min(int(m.group(2) or n - 1), n - 1)
            if a > b:
                return self.send(416, {"error": "bad range"})
        self.send_response(206 if m else 200)
        if m:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, n))
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        self.end_headers()
        self.wfile.write(d[a:b + 1])

    def send_picture(self, key, n):
        with log.lock:
            e = next((e for e in log.entries if e["id"] == key), None)
        try:
            if not 1 <= int(n) <= len(e["pictures"]):
                raise KeyError(n)
            with open(R.picture(os.path.join(R.FOLDER, e["file"]), int(n)), "rb") as f:
                d = f.read()
        except (TypeError, ValueError, KeyError, OSError):
            return self.send(404, {"error": "no such picture"})
        self.send(200, d, "image/png")

    def send_export(self, q):
        """A ZIP for evidence or reports. count=1: only how much it would be."""
        start, end, channel = (q.get(k, [""])[0] for k in ("from", "to", "channel"))
        try:
            start, end = (time.strftime("%Y-%m-%d %H:%M:%S", time.strptime(t.replace("T", " ")[:16], "%Y-%m-%d %H:%M")) for t in (start, end))
        except ValueError:
            return self.send(400, {"error": "Give the start and the end."})
        end = end[:-2] + "59"                               # the last minute too
        found = export.choose(log, start, end, channel)
        size = sum(e["seconds"] for e in found) * 2 * R.FS
        if q.get("count"):
            return self.send(200, {"count": len(found), "mb": round(size / 1e6, 1)})
        if size > 2e9:
            return self.send(413, {"error": "Too long: choose less than 20 hours of recordings."})
        if not exporting.acquire(blocking=False):
            return self.send(409, {"error": "Another export is being made. Try again in a minute."})
        path = None
        try:
            path = export.build(log, start, end, channel, q.get("note", [""])[0][:200], PLACES)
            with open(path, "rb") as f:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(os.path.getsize(path)))
                self.send_header("Content-Disposition", 'attachment; filename="2m-report_%s_%s.zip"' % (start[:16].replace(" ", "_").replace(":", ""), end[:16].replace(" ", "_").replace(":", "")))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 1 << 18)
        finally:
            exporting.release()
            if path:
                os.remove(path)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self.door.allowed(self.headers.get("Cookie")):    # nothing else is served without the password
            if u.path in ("/", "/index.html", "/login"):
                return self.send(200, gate.PAGE % b"", "text/html; charset=utf-8")
            return self.send(401, {"error": "log in first"})
        if u.path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "web", "index.html"), "rb") as f:
                self.send(200, f.read(), "text/html; charset=utf-8")
        elif u.path == "/api/status":
            s = dict(status(), local=not self.public and self.peer() == "127.0.0.1", edit=self.may_edit(), export=not self.public, pc=pc.look())
            if self.public:                                 # nothing about this PC
                s.update(channels=[c for c in s["channels"] if c["name"] not in R.INPUTS], folder=None, pc=False, error=s["error"] and "The receiver has a problem.")
            self.send(200, s)
        elif u.path == "/api/log":                          # newest first
            want, day = q.get("channel", [""])[0], q.get("day", [""])[0]
            hit = texts.mentioned() if texts else set()
            with log.lock:
                e = [x for x in log.entries if (not want or x["channel"] == want)
                     and x["time"].startswith(day) and not (self.public and x["channel"] in R.INPUTS)]
            n = sum(x["id"] in hit for x in e)
            if q.get("mention"):                            # only those with a term of the watch list
                e = [x for x in e if x["id"] in hit]
            groups, few = {}, []                            # each channel, the one heard last first
            for x in reversed(e):
                g = groups.setdefault(x["channel"], {"name": x["channel"], "mhz": x["mhz"], "last": x["time"], "found": 0, "mentions": 0,
                                                     "place": PLACES.get(x["channel"], x["place"])})
                g["found"] += 1
                g["last"] = max(g["last"], x["time"])
                g["mentions"] += x["id"] in hit
                if g["found"] <= (300 if want else 50) and len(few) < 2000:      # so that a busy one leaves room for the others
                    few.append(x)
            self.send(200, {"groups": sorted(groups.values(), key=lambda g: g["last"], reverse=True), "found": len(e), "mentions": n, "mail": dict(mail.state(), sent=0, waiting=0, error=None) if self.public else mail.state(), "transcripts": bool(texts and texts.ready), "entries":
                            [dict({k: v for k, v in x.items() if not (self.public and k in PRIVATE)}, place=PLACES.get(x["channel"], x["place"]), said=texts.get(x["id"]) if texts else None) for x in few]})
        elif u.path == "/api/packets":                      # newest first
            e, stations = log.packets.shown()
            self.send(200, {"entries": e, "stations": stations, "report": log.packets.gate.state()})
        elif u.path == "/api/ft8":                          # newest first
            self.send(200, {"entries": log.ft8.newest(200), "furthest": log.ft8.furthest(), "report": log.ft8.reporter.state()})
        elif u.path == "/api/msk":                          # newest first
            self.send(200, {"entries": log.msk.newest(200), "furthest": log.msk.furthest(), "report": bool(log.msk.reporter.station)})
        elif u.path == "/api/wspr":                         # newest first
            self.send(200, {"entries": log.wspr.newest(200), "furthest": log.wspr.furthest(), "report": log.wspr.net.state()})
        elif u.path == "/api/digital":                      # newest first
            self.send(200, {"entries": log.digital.shown(self.public)})
        elif u.path == "/api/opening":                      # is 2 m open?
            self.send(200, opened.state())
        elif u.path == "/api/cw":                           # newest first
            self.send(200, {"entries": log.cw.newest(200)})
        elif u.path == "/api/beacon":                       # GB3NGI, newest first, 24 hours
            self.send(200, {"entries": [{k: v for k, v in e.items() if not (self.public and k == "jt65")} for e in log.beacon.recent()], "offset": log.beacon.offset()})
        elif u.path == "/api/meteors":                      # that reflected GB3NGI; not for guests
            self.send(200, {"on": False, "entries": []} if self.public else dict(log.beacon.meteors.shown(sum(e["heard"] for e in log.beacon.recent())), on=True))
        elif u.path == "/api/carriers":                     # weak ones on the inputs of repeaters; not for guests
            self.send(200, {"on": not self.public, "entries": [] if self.public else log.weak.shown(log.known)})
        elif u.path == "/api/aircraft":                     # reflections of GB3NGI
            self.send(200, {"entries": log.beacon.aircraft.shown()})
        elif u.path == "/api/qpsk":                         # newest first
            self.send(200, {"entries": log.qpsk.newest(200), "report": log.qpsk.reporter.state()})
        elif u.path == "/api/oscar":                        # reports to OscarWatch; not for guests
            self.send(200, {"on": False, "entries": []} if self.public else log.packets.oscar.state())
        elif u.path == "/api/transmitters":                 # heard directly, with their fingerprints; not for guests
            self.send(200, {"stations": [] if self.public else log.known.shown()})
        elif u.path == "/api/transmissions" and not self.public:       # of one station, n; without: that fit several
            n = q.get("n", [""])[0]
            self.send(200, {"entries": log.transmissions(int(n) if n.isdecimal() and len(n) < 10 else None)})
        elif u.path == "/api/iss":                          # passes in the next 24 hours
            self.send(200, dict(iss.state(), sonate=sonate.state()))
        elif u.path == "/api/activity":                     # lowest frequency first
            self.send(200, {"entries": log.activity.entries(), "levels": log.activity.levels(), "data": [R.APRS, R.ISS, R.FT8, R.MSK, R.CW, R.QPSK, R.BEACON, R.WSPR],
                            "step": R.STEP, "from": R.CENTRE - R.Activity.EDGE * R.STEP,
                            "to": R.CENTRE + R.Activity.EDGE * R.STEP, "keep": R.Activity.KEEP_DAYS})
        elif u.path == "/api/waterfall":                    # 24 hours in steps of 10 minutes
            self.send(200, log.activity.waterfall())
        elif u.path == "/api/export" and not self.public:   # guests listen, they do not take it all away
            self.send_export(q)
        elif u.path == "/api/pictures":                     # SSTV, newest first
            self.send(200, {"entries": log.pictures(), "ready": R.sstv.ready()})
        elif u.path == "/api/picture":
            self.send_picture(q.get("id", [""])[0], q.get("n", ["1"])[0])
        elif u.path == "/api/audio":
            key = q.get("id", [""])[0]
            if self.public and key.rpartition("_")[2] in R.INPUTS:      # whoever disturbs a repeater need not know that it is heard here
                return self.send(404, {"error": "no such recording"})
            self.send_audio(key)
        else:
            self.send(404, {"error": "not found"})

    def log_in(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 1000:
            return self.send(400, {"error": "bad request"})
        given = parse_qs(self.rfile.read(n).decode("utf-8", "replace")).get("password", [""])[0]
        cookie, err = self.door.enter(self.peer(), given)
        if err:
            return self.send(403, gate.PAGE % err.encode(), "text/html; charset=utf-8")
        self.send_response(303)
        self.send_header("Set-Cookie", cookie)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/login":
            return self.log_in()
        if not self.door.allowed(self.headers.get("Cookie")):
            return self.send(401, {"error": "log in first"})
        here = not self.public and self.peer() == "127.0.0.1"
        if not (here or u.path in ("/api/text", "/api/oscar", "/api/interference", "/api/station") and self.may_edit()):
            return self.send(403, {"error": "Only the PC with the dongle can start or stop, and only the home network can correct."})
        origin = self.headers.get("Origin")
        if origin and origin not in (("http://%s:%d" % (HOST, PORT), "http://localhost:%d" % PORT) if here else ("http://" + (self.headers.get("Host") or ""),)):
            return self.send(403, {"error": "cross-site request refused"})
        if u.path == "/api/start":
            try:
                gain = float(parse_qs(u.query).get("gain", ["36"])[0])
            except ValueError:
                gain = -1
            if not 0 <= gain <= 50:
                return self.send(400, {"error": "Gain must be 0 to 50 dB."})
            err = start(gain)
            return self.send(409, {"error": err}) if err else self.send(202, {"started": gain})
        if u.path == "/api/text":                           # {"id", "text"}; text null: the first one again
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n)) if 0 < n <= 100000 else None
                key, text = d["id"], d["text"]
                if not isinstance(key, str) or not (text is None or isinstance(text, str) and len(text) <= 20000):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.send(400, {"error": "bad request"})
            err = texts.edit(key, text) if texts else "No texts."
            return self.send(409, {"error": err}) if err else self.send(200, {"saved": True})
        if u.path == "/api/oscar":                          # {"id", "send"}: the click on a report that waits
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n)) if 0 < n <= 1000 else None
                key, send = d["id"], d["send"]
                if not isinstance(key, str) or not isinstance(send, bool):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.send(400, {"error": "bad request"})
            err = log.packets.oscar.decide(key, send)
            return self.send(409, {"error": err}) if err else self.send(200, {"saved": True})
        if u.path == "/api/interference":                   # {"time", "channel", "marked"}
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n)) if 0 < n <= 1000 else None
                when, channel, on = d["time"], d["channel"], d["marked"]
                if not isinstance(when, str) or not isinstance(channel, str) or not isinstance(on, bool):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.send(400, {"error": "bad request"})
            err = log.known.mark(when, channel, on)
            return self.send(409, {"error": err}) if err else self.send(200, {"saved": True})
        if u.path == "/api/station":                        # {"n", "call"}, null: none; or {"n", "forget": true}
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n)) if 0 < n <= 1000 else None
                if type(d["n"]) is not int or not 0 < d["n"] < 1 << 31 or d.get("forget") is not True and not (d["call"] is None or isinstance(d["call"], str)):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.send(400, {"error": "bad request"})
            err = log.known.forget(d["n"]) if d.get("forget") else log.known.name(d["n"], d["call"])
            return self.send(409, {"error": err}) if err else self.send(200, {"saved": True})
        if u.path == "/api/stop":
            with lock:
                if radio["state"] != "off":
                    radio["state"] = "stopping"
                    radio["monitor"].stop()
            return self.send(202, {"stopping": True})
        self.send(404, {"error": "not found"})


class Guest(Handler):
    """The public address: Tailscale Funnel passes it to GUEST_PORT, and nothing else
    does. Its own password; look and listen only."""
    door, public, timeout = guests, True, 30                # s: for one that connects and says nothing


class GuestServer(Server):
    """No more than 40 at once, so that strangers cannot keep this PC from recording."""
    room = threading.BoundedSemaphore(40)

    def process_request(self, request, address):
        if not self.room.acquire(blocking=False):
            return self.shutdown_request(request)
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.room.release()

    def handle_error(self, request, address):
        pass


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--gain", type=float, default=36)
    a.add_argument("--no-start", action="store_true", help="wait for the Start button")
    a.add_argument("--lan", action="store_true", help="let other PCs on the network look and listen")
    a.add_argument("--set-password", action="store_true", help="ask for a new password for the page, and end")
    a.add_argument("--guest-password", action="store_true", help="the same for the public address")
    o = a.parse_args()
    if o.set_password or o.guest_password:
        import getpass
        new = getpass.getpass("New password for the page (not shown): ")
        if not new or new != getpass.getpass("Again: "):
            sys.exit("Not the same, or empty. Nothing changed.")
        if o.guest_password and len(new) < 14:
            sys.exit("Everybody can try this one: use 14 characters or more. Nothing changed.")
        gate.set_password(R.FOLDER, new, "guest" if o.guest_password else "login")
        sys.exit("Changed. It counts after a restart of the dashboard.")
    try:
        srv = Server(("0.0.0.0" if o.lan else HOST, PORT), Handler)
    except OSError:
        sys.exit("Port %d is in use: the monitor is probably running already." % PORT)
    if guests.d:                                            # without a guest password it does not exist
        try:
            threading.Thread(target=GuestServer((HOST, GUEST_PORT), Guest).serve_forever, daemon=True).start()
        except OSError:
            print("Port %d is in use: no public address." % GUEST_PORT, file=sys.stderr)
    texts = R.Transcriber(log, found=mail.add)
    threading.Thread(target=mail.run, daemon=True).start()
    threading.Thread(target=opened.run, daemon=True).start()
    threading.Thread(target=iss.run, daemon=True).start()
    threading.Thread(target=sonate.run, daemon=True).start()
    log.packets.oscar.up = {"ISS": iss.up, "SONATE-2": sonate.up}
    threading.Thread(target=log.packets.oscar.run, daemon=True).start()
    if not o.no_start:
        start(o.gain)
    print("Serving http://%s:%d  (Ctrl+C to stop)" % (HOST, PORT), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:                                                # save what is being recorded
        m = radio["monitor"]
        if m:
            m.stop()
            for _ in range(40):
                if radio["state"] == "off":
                    break
                time.sleep(0.1)
