"""Which flight reflected the beacon GB3NGI: from an ADS-B receiver on the web (dump1090, readsb, SkyAware: data/aircraft.json), the Doppler shift that
each aircraft must give, from its position and speed; then the one that fits what aircraft.py saw.

Off unless station.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio) has
  "adsb": {"url": "http://...", "lat": ..., "lon": ...}
lat and lon: where the antenna of this station is. 4 km off is 10 Hz off for an aircraft near here. Left out: those of "aprsis".
Nothing is sent to the receiver but the request. Its clock may be wrong: only the difference from this PC's counts."""
import bisect, json, math, os, statistics, sys, threading, time, urllib.request

BEACON, WAVE = (55.0625, -6.208, 500), 299792458 / 144.482e6         # IO65VB; m
EVERY, KEEP, GAP = 5, 900, 60                           # s: between requests; how long it is remembered; most between two positions
HZ, DRIFT = 4.0, 0.2                                    # most between expected and seen: Hz, Hz/s; the next one must be that much worse


def earth(lat, lon, h):
    """WGS 84 to m from the centre of the earth."""
    lat, lon, e = math.radians(lat), math.radians(lon), 6.69437999014e-3
    n = 6378137 / math.sqrt(1 - e * math.sin(lat) ** 2)
    return (n + h) * math.cos(lat) * math.cos(lon), (n + h) * math.cos(lat) * math.sin(lon), (n * (1 - e) + h) * math.sin(lat)


def shift(a, here):
    """a: an aircraft of aircraft.json. (Doppler shift in Hz of the beacon's signal by way of it, km from here, height in m), or None without position or speed."""
    try:
        lat, lon, high, v, course = a["lat"], a["lon"], a.get("alt_geom", a.get("alt_baro")), a["gs"] * 0.514444, math.radians(a["track"])
        up, high = a.get("baro_rate", a.get("geom_rate", 0)) * 0.00508, high * 0.3048
    except (KeyError, TypeError):                       # "ground" is not a height
        return None
    p, la, lo, east, north = earth(lat, lon, high), math.radians(lat), math.radians(lon), v * math.sin(course), v * math.cos(course)
    out = up * math.cos(la) - north * math.sin(la)
    speed = out * math.cos(lo) - east * math.sin(lo), out * math.sin(lo) + east * math.cos(lo), north * math.cos(la) + up * math.sin(la)
    rate, far = 0, []
    for end in (earth(*here), earth(*BEACON)):
        way = [x - y for x, y in zip(p, end)]
        far.append(math.sqrt(sum(x * x for x in way)))
        rate += sum(x * y for x, y in zip(way, speed)) / far[-1]
    return -rate / WAVE, far[0] / 1000, high


def station(folder):
    """What station.json says about it, or None if it is off."""
    try:
        with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
            all = json.load(f)
        s = all.get("adsb")
        if not s:
            return None
        at = s if "lat" in s else all["aprsis"]
        s = {"url": s["url"].rstrip("/"), "lat": float(at["lat"]), "lon": float(at["lon"])}
        if s["url"].startswith(("http://", "https://")) and abs(s["lat"]) <= 90 and abs(s["lon"]) <= 180:
            return s
        print("station.json: adsb is not valid; flights are not named", file=sys.stderr)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        print("station.json cannot be used for adsb: %s" % type(e).__name__, file=sys.stderr)
    return None


class Flights:
    """add() what the receiver says; find() the flight."""
    def __init__(self, s):
        self.s, self.here, self.lock, self.tracks, self.slow = s, s and (s["lat"], s["lon"], 110), threading.Lock(), {}, []

    def start(self):
        if self.s:
            threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            t = time.time()
            try:
                with urllib.request.urlopen(self.s["url"] + "/data/aircraft.json", timeout=8) as r:
                    got = json.loads(r.read(4000000))
                self.add(got, (t + time.time()) / 2)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):     # away for a while: no names
                pass
            time.sleep(max(1, EVERY - time.time() + t))

    def add(self, got, now):
        """got: aircraft.json, now: seconds since 1970 here."""
        with self.lock:
            if self.slow and abs(now - got["now"] - statistics.median(self.slow)) > 3:
                self.slow, self.tracks = [], {}         # its clock was put right: begin again
            self.slow = (self.slow + [now - got["now"]])[-25:]
            slow = statistics.median(self.slow)
            for a in got["aircraft"]:
                s = shift(a, self.here) if isinstance(a.get("seen_pos"), (int, float)) and a["seen_pos"] < 30 else None
                if s:
                    row, t = self.tracks.setdefault(str(a.get("hex"))[:8], []), got["now"] + slow - a["seen_pos"]
                    if not row or t > row[-1][0] + 0.5:
                        row.append((t,) + s + (str(a.get("flight") or "").strip()[:8],))
            for k in [k for k, row in self.tracks.items() if row[-1][0] < now - KEEP]:
                del self.tracks[k]
            for row in self.tracks.values():
                while row[0][0] < now - KEEP:
                    row.pop(0)

    def expected(self, t):
        """[(Hz, Hz/s, km, m, flight or hex)] of all aircraft at t."""
        out = []
        with self.lock:
            for k, row in self.tracks.items():
                def at(t):
                    i = bisect.bisect(row, (t,))
                    if not 0 < i < len(row) or row[i][0] - row[i - 1][0] > GAP:
                        return None
                    (t0, *a), (t1, *b) = row[i - 1], row[i]
                    w = (t - t0) / (t1 - t0)
                    return [x + w * (y - x) for x, y in zip(a[:3], b[:3])]
                a, m, b = at(t - 7), at(t), at(t + 7)
                if a and m and b:
                    out.append((m[0], (b[0] - a[0]) / 14, m[1], m[2], next((r[4] for r in reversed(row) if r[4]), "") or k))
        return out

    def find(self, t, doppler, drift):
        """{"flight", "km": from here, "high": m} of the one that fits what was seen at t, or None: none does, or two do."""
        fits = sorted((math.hypot((hz - doppler) / HZ, (r - drift) / DRIFT), km, high, name) for hz, r, km, high, name in self.expected(t))
        if not fits or fits[0][0] > 1 or len(fits) > 1 and fits[1][0] < fits[0][0] + 1:
            return None
        return {"flight": fits[0][3], "km": round(fits[0][1]), "high": round(fits[0][2], -1)}
