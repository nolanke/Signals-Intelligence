"""Reports the satellites heard to OscarWatch (https://oscarwatch.org), which also passes them
on to AMSAT's status page unless that is turned off in its settings.

    py -3.13 tools/oscarwatch.py --setup        asks for a token (made at oscarwatch.org, Settings, API tokens)
    py -3.13 tools/oscarwatch.py --auto on      sends without a click on the page; off: every report waits for one

Off without a token. oscarwatch.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio)
holds it, encrypted for this Windows user; oscar.json there holds the reports.
What is sent: satellite, mode, status and time. OscarWatch adds the callsign and the locator of
the account; both are public there. API: https://oscarwatch.org/docs/satellite-status-api

Only what was heard is reported, never "off": silence here says little about the satellite."""
import getpass, json, os, re, sys, threading, time, urllib.error, urllib.request

from mentions import _read, _write, protect, unprotect

URL = "https://oscarwatch.org/api/v1/"
CLIENT = "C6472-2m-monitor/1.0"
RELAYS = {"RS0ISS": "ISS", "NA1SS": "ISS", "DP0SNX": "SONATE-2"}        # callsigns on 145.825 MHz
PACKET = {"ISS": "Packet", "SONATE-2": "APRS"}                          # their names for the modes
SSTV = {"ISS-V": ("ISS", "SSTV (VHF)"), "SONATE": ("SONATE-2", "SSTV")} # channel; they have none for the Chinese Space Station
PASS, LATE, KEEP = 45 * 60, 6.5 * 86400, 100                            # s: one report in a pass; they take 7 days; reports kept


def heard(src, path):
    """A packet of 145.825 MHz: (satellite, status) or None. A * marks what has repeated it: a
    station that only asks for a satellite is not one."""
    base = lambda c: c.split("-")[0]                                    # noqa: E731
    for c in path.split(","):
        if c.endswith("*") and base(c[:-1]) in RELAYS:
            return RELAYS[base(c[:-1])], "on"
    return (RELAYS[base(src)], "telemetry_only") if base(src) in RELAYS else None      # a beacon says nothing of the repeater


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):                                     # the token goes nowhere else
        return None


def ask(token, what, data=None, url=URL):
    """Returns the answer, a dict. Raises urllib.error.HTTPError or OSError."""
    q = urllib.request.Request(url + what, data=None if data is None else json.dumps(data).encode(), headers={
        "Authorization": "Bearer " + token, "Accept": "application/json", "Content-Type": "application/json", "User-Agent": CLIENT})
    with urllib.request.build_opener(_Stay).open(q, timeout=20) as r:
        d = json.loads(r.read(100000) or b"{}")
    return d if isinstance(d, dict) else {}


class Reports:
    """packet() and picture() what was heard; run() in a thread sends. up: for each satellite, a
    function that gives its elevation in degrees at a time, or None; set by web/server.py."""
    def __init__(self, folder, url=URL):
        self.conf, self.box, self.url = os.path.join(folder, "oscarwatch.json"), os.path.join(folder, "oscar.json"), url
        self.up, self.error, self.lock, self.new = {}, None, threading.Lock(), threading.Event()

    def packet(self, src, path, now):
        h = heard(src, path)
        return bool(h) and self.add(h[0], PACKET[h[0]], h[1], now)

    def picture(self, channel, p, at):
        """p: as from sstv.pictures(). A few lines, or lines without sync, could be noise."""
        return channel in SSTV and p["sync"] >= 60 and p["h"] >= 60 and self.add(*SSTV[channel], "on", at)

    def add(self, sat, mode, status, at):
        try:
            return self._add(sat, mode, status, at)
        except OSError as e:                                            # must not stop the receiver
            print("Could not keep a report for OscarWatch: %s" % e, file=sys.stderr)
            return False

    def _add(self, sat, mode, status, at):
        c = _read(self.conf, {})
        el = self.up[sat](at) if c.get("token") and sat in self.up else None
        if el is None or el < 0:                                        # below the horizon it was something else
            return False
        with self.lock:
            box = _read(self.box, [])
            for e in box:
                if (e["satellite"], e["mode"]) == (sat, mode) and abs(at - e["at"]) < PASS and (e["status"] == "on" or status != "on"):
                    return False
            # the relay heard after its beacon: that is the better report
            box = [e for e in box if not ((e["satellite"], e["mode"]) == (sat, mode) and abs(at - e["at"]) < PASS and e["state"] in ("waiting", "ready"))]
            box.append({"id": "%d-%s-%s" % (at * 1000, re.sub(r"\W", "", sat + mode), status), "satellite": sat, "mode": mode, "status": status, "at": int(at),
                        "elevation": round(el), "state": "ready" if c.get("auto") is True else "waiting"})
            _write(self.box, box[-KEEP:])
        self.new.set()
        return True

    def decide(self, key, send):
        """The click on the page. Returns an error text, or None."""
        with self.lock:
            box = _read(self.box, [])
            e = next((e for e in box if e["id"] == key and e["state"] == "waiting"), None)
            if not e:
                return "This report no longer waits."
            e["state"] = "ready" if send else "discarded"
            _write(self.box, box)
        self.new.set()
        return None

    def _mark(self, key, state, why=None):
        with self.lock:
            box = _read(self.box, [])
            for e in box:
                if e["id"] == key:
                    e.update(state=state, **({"why": why} if why else {}))
            _write(self.box, box)

    def step(self, now=None):
        """Sends one report. Returns the seconds until the next look."""
        now, c = now or time.time(), _read(self.conf, {})
        with self.lock:
            box = _read(self.box, [])
        for e in box:
            if e["state"] in ("waiting", "ready") and now - e["at"] > LATE:
                self._mark(e["id"], "too old")
        e = next((e for e in box if e["state"] == "ready" and now - e["at"] <= LATE), None)
        if not e or not c.get("token"):
            return 60
        try:
            ask(unprotect(c["token"]), "satellite-status/reports", {"satellite": e["satellite"], "mode": e["mode"], "status": e["status"],
                "observed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e["at"])), "client": CLIENT}, self.url)
        except urllib.error.HTTPError as x:
            if x.code == 422:                                           # will never be taken; the others may
                self._mark(e["id"], "refused", "OscarWatch does not know this satellite or mode, or refused the time")
                return 2
            self.error = {401: "OscarWatch refuses the token", 403: "the OscarWatch profile needs a callsign and a gridsquare",
                          404: "OscarWatch takes no reports at the moment"}.get(x.code, "OscarWatch answered %d" % x.code)
            return 3600 if x.code in (401, 403, 404) else 600
        except (OSError, ValueError) as x:                              # sent twice does no harm: they leave out the second
            self.error = "no connection to OscarWatch" if isinstance(x, OSError) else "OscarWatch gave no usable answer"
            return 300
        self.error = None
        self._mark(e["id"], "sent")
        return 2

    def run(self):
        while True:
            self.new.clear()
            was = self._changed()
            try:
                wait = self.step()
            except OSError as e:                                        # the disk
                self.error, wait = str(e), 300
            end = time.time() + wait
            while time.time() < end and self._changed() == was and not (wait == 60 and self.new.is_set()):      # a new token is tried at once
                time.sleep(min(2, wait))

    def _changed(self):
        try:
            return os.path.getmtime(self.conf)
        except OSError:
            return 0

    def state(self):
        c = _read(self.conf, {})
        with self.lock:
            box = _read(self.box, [])
        return {"on": bool(c.get("token")), "auto": c.get("auto") is True, "error": self.error,
                "entries": [dict(e, time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["at"]))) for e in reversed(box)]}


def setup(folder):
    conf = os.path.join(folder, "oscarwatch.json")
    print("Make a token at https://oscarwatch.org, Settings, API tokens.")
    token = getpass.getpass("Token (not shown): ").strip()
    if not re.fullmatch(r"[\x21-\x7e]+", token):
        sys.exit("Nothing changed.")
    try:
        d = ask(token, "me")
    except urllib.error.HTTPError as e:
        sys.exit("OscarWatch refused it (%d). Nothing changed." % e.code)
    except (OSError, ValueError):
        sys.exit("No connection to OscarWatch. Nothing changed.")
    _write(conf, dict(_read(conf, {}), token=protect(token)))
    for k in ("data", "user"):
        d = d[k] if isinstance(d.get(k), dict) else d
    print("OscarWatch accepted it. Reports go out as %s, %s." % (d.get("callsign") or "the callsign", d.get("gridsquare") or "with the gridsquare of your profile"))
    print("Each report waits for a click on the page." if _read(conf, {}).get("auto") is not True else "Reports are sent without a click.")


if __name__ == "__main__":
    FOLDER = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "C6472-radio")
    if sys.argv[1:] == ["--setup"]:
        setup(FOLDER)
    elif len(sys.argv) == 3 and sys.argv[1] == "--auto" and sys.argv[2] in ("on", "off"):
        f = os.path.join(FOLDER, "oscarwatch.json")
        _write(f, dict(_read(f, {}), auto=sys.argv[2] == "on"))
        print("Reports from now on: " + ("sent without a click." if sys.argv[2] == "on" else "each waits for a click on the page."))
    else:
        sys.exit(__doc__)
