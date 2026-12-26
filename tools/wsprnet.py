"""Reports the WSPR stations heard to WSPRnet (https://wsprnet.org), one request for each, in the
form that WSJT-X uses (Network/wsprnet.cpp).

Off unless station.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio) has "wsprnet": true
beside the callsign and locator. What is sent, and becomes public: that callsign and locator, the name
of this program, and for each station heard its callsign, locator, power, frequency, drift, strength and
time. Only messages decoded off the air are reported."""
import collections, json, os, sys, threading, time, urllib.parse, urllib.request
from pskreporter import CALL, GRID

URL = "http://wsprnet.org/post/"                        # as in WSJT-X
VERSION, DIAL = "C6472 2m monitor 1.0", 144.489         # MHz, upper sideband
OLD = 6 * 3600                                          # s: what could not be sent by then is dropped


def station(folder):
    """The settings, or None if reporting is off."""
    try:
        with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
            s = json.load(f)
        if s.get("wsprnet") is not True:
            return None
        s = {"callsign": s["callsign"].strip().upper(), "locator": s["locator"].strip()}
        if CALL.match(s["callsign"]) and GRID.match(s["locator"]):
            return s
        print("station.json: the callsign or locator is not valid; no WSPR is reported", file=sys.stderr)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        print("station.json cannot be used: %r" % e, file=sys.stderr)
    return None


class Reporter:
    def __init__(self, station, url=URL, every=1.0, again=300):
        self.station, self.url, self.every, self.again = station, url, every, again
        self.wait, self.sent, self.last, self.error = collections.deque(maxlen=500), 0, None, None
        self.more = threading.Event()
        if station:
            threading.Thread(target=self._run, daemon=True).start()

    def add(self, call, grid, dbm, hz, snr, dt, drift, at):
        """A station heard in the 2 minutes from `at` (seconds since 1970) on hz. Returns True if it will be sent."""
        if not self.station or not CALL.match(call) or call == self.station["callsign"]:
            return False
        t = time.gmtime(at)
        self.wait.append((at, {"function": "wspr", "date": time.strftime("%y%m%d", t), "time": time.strftime("%H%M", t), "sig": "%d" % snr, "dt": "%.1f" % dt,
                               "drift": "%d" % round(drift), "tqrg": "%.6f" % (hz / 1e6), "tcall": call, "tgrid": grid, "dbm": "%d" % dbm, "version": VERSION,
                               "rcall": self.station["callsign"], "rgrid": self.station["locator"], "rqrg": "%.6f" % DIAL, "mode": "2"}))
        self.more.set()
        return True

    def _run(self):
        while True:
            self.more.wait()
            self.more.clear()
            while self.wait:
                at, spot = self.wait[0]
                if time.time() - at < OLD:
                    try:
                        q = urllib.request.Request(self.url, urllib.parse.urlencode(spot).encode(), {"User-Agent": "c6472-2m-monitor"})
                        with urllib.request.urlopen(q, timeout=30) as r:
                            said = r.read(2000).decode("utf-8", "replace")
                        if "spot(s) added" in said:
                            self.sent, self.last, self.error = self.sent + 1, time.strftime("%H:%M"), None
                        else:                           # sending it again would not help
                            self.error = "WSPRnet did not take a report: " + " ".join(said.split())[:120]
                    except (OSError, ValueError) as e:
                        self.error = str(e)
                        time.sleep(self.again)
                        continue
                self.wait.popleft()
                time.sleep(self.every)

    def state(self):
        return self.station and {"callsign": self.station["callsign"], "locator": self.station["locator"], "sent": self.sent,
                                 "waiting": len(self.wait), "last": self.last, "error": self.error}
