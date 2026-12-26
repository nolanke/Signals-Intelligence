"""When the International Space Station and the satellite SONATE-2 pass over, for their
packets on 145.825 MHz and pictures on 145.800 and 145.880.

The orbits come from CelesTrak (celestrak.org), downloaded once a day; those
requests say nothing about this station. The passes are worked out here, for the
locator in station.json. Without that file nothing is downloaded or shown.

SGP4 for near-earth orbits, WGS-72 constants: Hoots and Roehrich, Spacetrack
Report No. 3, with the corrections of Vallado et al., AIAA 2006-6753."""
import calendar, json, math, os, re, sys, threading, time, urllib.request

URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR=%s&FORMAT=TLE"
ISS, SONATE = ("25544", "iss.json"), ("59112", "sonate.json")      # number in the catalogue, file for the orbit
EVERY, RETRY, OLD = 86400, 6 * 3600, 14 * 86400             # s; older orbits are not used
LOWEST = 10                                                 # degrees: lower passes are left out
TWOPI = 2 * math.pi
RE, MU, J2, J3, J4 = 6378.135, 398600.8, 0.001082616, -0.00000253881, -0.00000165597
KE = 60 / math.sqrt(RE ** 3 / MU)


def tle_ok(a, b, number=ISS[0]):
    return all(len(s) == 69 and s[0] == n and s[2:7] == number and s[68].isdigit() and
               sum(int(c) if c.isdigit() else c == "-" for c in s[:68]) % 10 == int(s[68])
               for s, n in ((a, "1"), (b, "2")))


class Orbit:
    """at(unix time) gives km in the TEME frame."""
    def __init__(self, a, b, number=ISS[0]):
        if not tle_ok(a, b, number):
            raise ValueError("not an orbit of this satellite")
        year = 2000 + int(a[18:20])
        self.epoch = calendar.timegm((year, 1, 1, 0, 0, 0)) + (float(a[20:32]) - 1) * 86400
        self.bstar = bstar = float(a[53] + "." + a[54:59].replace(" ", "0")) * 10 ** int(a[59:61])
        self.i, self.node, self.w, self.m = (math.radians(float(b[x:y])) for x, y in ((8, 16), (17, 25), (34, 42), (43, 51)))
        self.e = e = float("." + b[26:33])
        n0 = float(b[52:63]) * TWOPI / 1440                 # radians a minute
        c = self.c = math.cos(self.i)
        s = self.s = math.sin(self.i)
        c2 = c * c
        o2 = 1 - e * e                                      # beta squared
        # the mean motion without the part Kozai's definition adds
        a1 = (KE / n0) ** (2 / 3)
        d1 = 0.75 * J2 * (3 * c2 - 1) / (math.sqrt(o2) * o2)
        d = d1 / (a1 * a1)
        ao = a1 * (1 - d * d - d * (1 / 3 + 134 * d * d / 81))
        self.n = n = n0 / (1 + d1 / (ao * ao))
        self.a = ao = (KE / n) ** (2 / 3)
        if (ao * (1 - e) - 1) * RE < 220 or TWOPI / n >= 225:
            raise ValueError("this orbit needs another model")
        s4, q4 = 1 + 78 / RE, ((120 - 78) / RE) ** 4
        po = ao * o2
        xi = 1 / (ao - s4)
        self.eta = eta = ao * e * xi
        eta2, ee = eta * eta, e * eta
        psi = abs(1 - eta2)
        k = q4 * xi ** 4
        k1 = k / psi ** 3.5
        cc2 = k1 * n * (ao * (1 + 1.5 * eta2 + ee * (4 + eta2)) + 0.375 * J2 * xi / psi * (3 * c2 - 1) * (8 + 3 * eta2 * (8 + eta2)))
        self.c1 = c1 = bstar * cc2
        c3 = -2 * k * xi * (J3 / J2) * n * s / e if e > 1e-4 else 0
        x1 = 1 - c2
        self.c4 = 2 * n * k1 * ao * o2 * (eta * (2 + 0.5 * eta2) + e * (0.5 + 2 * eta2) - J2 * xi / (ao * psi) * (
            -3 * (3 * c2 - 1) * (1 - 2 * ee + eta2 * (1.5 - 0.5 * ee)) + 0.75 * x1 * (2 * eta2 - ee * (1 + eta2)) * math.cos(2 * self.w)))
        self.c5 = 2 * k1 * ao * o2 * (1 + 2.75 * (eta2 + ee) + ee * eta2)
        t1 = 1.5 * J2 / (po * po) * n
        t2 = 0.5 * t1 * J2 / (po * po)
        t3 = -0.46875 * J4 / po ** 4 * n
        b0, c4 = math.sqrt(o2), c2 * c2
        self.md = n + 0.5 * t1 * b0 * (3 * c2 - 1) + 0.0625 * t2 * b0 * (13 - 78 * c2 + 137 * c4)
        self.wd = -0.5 * t1 * (1 - 5 * c2) + 0.0625 * t2 * (7 - 114 * c2 + 395 * c4) + t3 * (3 - 36 * c2 + 49 * c4)
        nd = -t1 * c
        self.nd = nd + (0.5 * t2 * (4 - 19 * c2) + 2 * t3 * (3 - 7 * c2)) * c
        self.nc = 3.5 * o2 * nd * c1
        self.wc = bstar * c3 * math.cos(self.w)
        self.mc = -2 / 3 * k * bstar / ee if e > 1e-4 else 0
        self.dm = (1 + eta * math.cos(self.m)) ** 3
        self.t2 = 1.5 * c1
        self.d2 = d2 = 4 * ao * xi * c1 * c1
        q = d2 * xi * c1 / 3
        self.d3 = d3 = (17 * ao + s4) * q
        self.d4 = d4 = 0.5 * q * ao * xi * (221 * ao + 31 * s4) * c1
        self.t3 = d2 + 2 * c1 * c1
        self.t4 = 0.25 * (3 * d3 + c1 * (12 * d2 + 10 * c1 * c1))
        self.t5 = 0.2 * (3 * d4 + 12 * c1 * d3 + 6 * d2 * d2 + 15 * c1 * c1 * (2 * d2 + c1 * c1))

    def at(self, when):
        t = (when - self.epoch) / 60
        c, s = self.c, self.s
        mdf, wdf = self.m + self.md * t, self.w + self.wd * t
        d = self.wc * t + self.mc * ((1 + self.eta * math.cos(mdf)) ** 3 - self.dm)
        mp, w = mdf + d, wdf - d
        node = self.node + self.nd * t + self.nc * t * t
        ta = 1 - self.c1 * t - self.d2 * t ** 2 - self.d3 * t ** 3 - self.d4 * t ** 4
        te = self.bstar * (self.c4 * t + self.c5 * (math.sin(mp) - math.sin(self.m)))
        tl = self.t2 * t ** 2 + self.t3 * t ** 3 + t ** 4 * (self.t4 + t * self.t5)
        a = self.a * ta * ta
        e = max(1e-6, self.e - te)
        n = KE / a ** 1.5
        # long-period terms, then Kepler's equation
        p = 1 / (a * (1 - e * e))
        ax = e * math.cos(w)
        ay = e * math.sin(w) - 0.5 * J3 / J2 * s * p
        u = (mp + w + self.n * tl - 0.25 * J3 / J2 * s * (3 + 5 * c) / (1 + c) * p * ax) % TWOPI
        x = u
        for _ in range(10):
            f = (u - ay * math.cos(x) + ax * math.sin(x) - x) / (1 - ax * math.cos(x) - ay * math.sin(x))
            x += max(-0.95, min(0.95, f))
            if abs(f) < 1e-12:
                break
        sx, cx = math.sin(x), math.cos(x)
        ec, es, el2 = ax * cx + ay * sx, ax * sx - ay * cx, ax * ax + ay * ay
        pl, r = a * (1 - el2), a * (1 - ec)
        b = math.sqrt(1 - el2)
        g = es / (1 + b)
        su, cu = a / r * (sx - ay - ax * g), a / r * (cx - ax + ay * g)
        s2, c2u = 2 * su * cu, 1 - 2 * su * su
        h = 0.5 * J2 / pl
        h2 = h / pl
        c2 = c * c
        # short-period terms
        r = r * (1 - 1.5 * h2 * b * (3 * c2 - 1)) + 0.5 * h * (1 - c2) * c2u
        su = math.atan2(su, cu) - 0.25 * h2 * (7 * c2 - 1) * s2
        node += 1.5 * h2 * c * s2
        inc = self.i + 1.5 * h2 * c * s * c2u
        sn, cn, su, cu = math.sin(node), math.cos(node), math.sin(su), math.cos(su)
        return (RE * r * (cn * cu - sn * math.cos(inc) * su), RE * r * (sn * cu + cn * math.cos(inc) * su), RE * r * math.sin(inc) * su)


def place(locator):
    """Latitude and longitude, degrees, of the middle of a Maidenhead locator."""
    m = re.match(r"([A-R])([A-R])(\d)(\d)(?:([A-X])([A-X]))?$", locator.strip().upper())
    if not m:
        raise ValueError("not a locator")
    a, b, c, d, e, f = m.groups()
    lon = (ord(a) - 65) * 20 - 180 + int(c) * 2 + ((ord(e) - 65 + 0.5) / 12 if e else 1)
    lat = (ord(b) - 65) * 10 - 90 + int(d) + ((ord(f) - 65 + 0.5) / 24 if f else 0.5)
    return lat, lon


def look(orbit, lat, lon, when):
    """Elevation and azimuth in degrees, seen from sea level."""
    d = when / 86400 + 2440587.5 - 2451545.0                # days from J2000; UTC for UT1
    c = d / 36525
    g = math.radians((67310.54841 + (876600 * 3600 + 8640184.812866) * c + 0.093104 * c * c - 6.2e-6 * c ** 3) / 240 % 360)
    x, y, z = orbit.at(when)
    x, y = x * math.cos(g) + y * math.sin(g), y * math.cos(g) - x * math.sin(g)
    la, lo, f = math.radians(lat), math.radians(lon), 1 / 298.257223563
    n = 6378.137 / math.sqrt(1 - f * (2 - f) * math.sin(la) ** 2)
    x -= n * math.cos(la) * math.cos(lo)
    y -= n * math.cos(la) * math.sin(lo)
    z -= n * (1 - f) ** 2 * math.sin(la)
    k = x * math.cos(lo) + y * math.sin(lo)
    up, north, east = k * math.cos(la) + z * math.sin(la), z * math.cos(la) - k * math.sin(la), y * math.cos(lo) - x * math.sin(lo)
    return math.degrees(math.asin(up / math.sqrt(up * up + north * north + east * east))), math.degrees(math.atan2(east, north)) % 360


def passes(orbit, lat, lon, start, seconds=86400, lowest=LOWEST):
    """Those not yet over at start: above the horizon from, to; highest elevation and when."""
    el = lambda t: look(orbit, lat, lon, t)[0]              # noqa: E731

    def edge(a, b):                                         # the horizon, between a and b
        up = el(b) > 0
        while b - a > 0.5:
            m = (a + b) / 2
            a, b = (a, m) if (el(m) > 0) == up else (m, b)
        return b
    out, rise, step = [], None, 30
    t, was = start - 1200, False                            # a pass lasts 11 minutes at most
    while t < start + seconds or rise:
        now = el(t) > 0
        if now and not was:
            rise = edge(t - step, t)
        elif was and not now:
            a, b = rise, edge(t - step, t)
            end = b
            while b - a > 0.5:                              # one peak
                p, q = a + (b - a) / 3, b - (b - a) / 3
                a, b = (p, b) if el(p) < el(q) else (a, q)
            top = el(a)
            if top >= lowest and end > start:
                side = lambda t: ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int(look(orbit, lat, lon, t)[1] / 45 + 0.5) % 8]    # noqa: E731
                out.append({"start": round(rise), "end": round(end), "top": round(a), "max": round(top), "from": side(rise), "to": side(end)})
            rise = None
        was = now
        t += step
    return out


class Passes:
    """Keeps the orbit in a file in the folder; run() in a thread keeps it new."""
    def __init__(self, folder, get=None, which=ISS):
        self.number = which[0]
        self.file, self.get = os.path.join(folder, which[1]), get or self._get
        self.lock, self.where, self.orbit, self.fetched, self.error = threading.Lock(), None, None, 0, None
        self.list, self.until = [], 0
        try:
            with open(os.path.join(folder, "station.json"), encoding="utf-8") as f:
                self.where = place(json.load(f)["locator"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            print("station.json has no usable locator: no pass times", file=sys.stderr)
            return
        try:
            with open(self.file, encoding="utf-8") as f:
                d = json.load(f)
            self.orbit, self.fetched = Orbit(*d["tle"], self.number), d["fetched"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _get(self):
        with urllib.request.urlopen(URL % self.number, timeout=30) as r:
            return r.read(2000).decode("ascii", "replace")

    def refresh(self, now):
        """Downloads if it is time to. Returns the seconds until the next look."""
        if not self.where:
            return None
        left = self.fetched + EVERY - now
        if 0 < left <= EVERY:
            return left
        try:
            a, b = [x.rstrip() for x in self.get().splitlines() if x[:2] in ("1 ", "2 ")]
            orbit = Orbit(a, b, self.number)
            with open(self.file + ".new", "w", encoding="utf-8") as f:
                json.dump({"fetched": now, "tle": [a, b]}, f)
            os.replace(self.file + ".new", self.file)
        except Exception as e:                              # no network, or not an orbit
            self.error = str(e) or type(e).__name__
            return RETRY
        with self.lock:
            self.orbit, self.fetched, self.error, self.until = orbit, now, None, 0
        return EVERY

    def run(self):
        while True:
            wait = self.refresh(time.time())
            if wait is None:
                return
            time.sleep(max(1, wait))

    def up(self, when):
        """Elevation in degrees, negative below the horizon; None if it is not known."""
        with self.lock:
            o = self.orbit
        return look(o, *self.where, when)[0] if self.where and o and abs(when - o.epoch) < OLD else None

    def state(self, now=None):
        now = now or time.time()
        with self.lock:
            fresh = self.orbit and abs(now - self.orbit.epoch) < OLD
            if fresh and now >= self.until:                 # a day and an hour, worked out hourly
                self.list, self.until = passes(self.orbit, *self.where, now, 90000), now + 3600
            return {"now": now, "on": bool(self.where), "lowest": LOWEST, "orbit": self.orbit.epoch if self.orbit else None, "error": self.error,
                    "passes": [p for p in self.list if now < p["end"] and p["start"] < now + 86400] if fresh else []}
