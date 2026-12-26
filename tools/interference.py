"""Which transmissions come from the same transmitter, by their fingerprints (calls.fingerprint()), and those that the user has
marked as interference. A match is a reason to look closer, never a proof: two radios can be alike. It works only for a
station received directly. On a repeater's output it is always the repeater that is measured, so those are left out.
The sound does not count: it can be a bare carrier, noise or music. Nor does another CTCSS tone, or none: every repeater wants its own."""
import contextlib, json, os, re, sqlite3, threading, time

NEAR, FAR = 60, 150         # Hz between two carriers: if nothing else speaks for it, and if something does
TONES = [v / 10 for v in (670, 693, 719, 744, 770, 797, 825, 854, 885, 915, 948, 974, 1000, 1035, 1072, 1109, 1148, 1188, 1230, 1273, 1318, 1365, 1413, 1462, 1514,
                          1567, 1598, 1622, 1655, 1679, 1713, 1738, 1773, 1799, 1835, 1862, 1899, 1928, 1966, 1995, 2035, 2065, 2107, 2181, 2257, 2291, 2336, 2418, 2503, 2541)]


def direct(channel):
    """Is it the station itself that is heard there, not a repeater?"""
    return not re.fullmatch(r"RV\d+", channel)


def curve(start):
    """How the frequency settles, without single spikes, or None if speech or a tone covers it."""
    if len(start) < 20 or sorted(abs(a - b) for a, b in zip(start, start[1:]))[len(start) // 2] > 25:
        return None
    return [sorted(start[max(0, i - 1):i + 2])[1 if 0 < i < len(start) - 1 else 0] for i in range(len(start))]


def settling(a, b):
    """1: two starts are alike, and far enough from straight to say something; -1: they differ; 0: cannot tell. The best of a few
    shifts, for the squelch opens in steps of 25.6 ms."""
    a, b = curve(a), curve(b)
    if not a or not b:
        return 0
    off = lambda s: [(x, y) for x, y in zip(a[max(0, s):], b[max(0, -s):])]
    d, size = min((sum(abs(x - y) for x, y in p) / len(p), max(sum(abs(x) for x, _ in p), sum(abs(y) for _, y in p)) / len(p)) for p in map(off, range(-6, 7)))
    return 1 if size > 40 and d < 0.3 * size else -1 if d > 60 else 0


def tones(a, b):
    """1: both have the same standard tone, off it by the same: rare, for most radios are right to 0.05 Hz; -1: off it by different
    amounts; 0: cannot tell. Then the difference in Hz, or None."""
    if not a or not b or abs(a[0] - b[0]) > 1.1:
        return 0, None
    d, off = abs(a[0] - b[0]), min(abs(a[0] - t) for t in TONES)
    return -1 if d > 0.12 else 1 if d <= 0.04 and off > 0.07 else 0, round(d, 2)


def rises(a, b):
    """Do two transmitters come on alike (calls.keyup())? Limits from 385 starts of 8 transmitters, 2026-12-26: 38% of the pairs of one transmitter are, 1% of those of
    two, but 14% of the worst pair. So it only helps to choose. Not alike says nothing: V17's comes on slowly or at once."""
    if not a or not b:
        return False
    low = -min(18, a["snr"] - 3, b["snr"] - 3)
    d = [max(x, low) - max(y, low) for x, y in zip(a["level"][7:45], b["level"][7:45])]
    f = [(x, y) for x, y in zip(a["freq"][16:40], b["freq"][16:40]) if x is not None and y is not None]
    if len(d) < 38 or len(f) < 16 or sum(v * v for v in d) / len(d) > 0.6 ** 2:
        return False
    f = [sum(x - y for x, y in f[i:i + 4]) / 4 for i in range(len(f) - 3)]
    return sum(v * v for v in f) / len(f) <= 150 ** 2


def apart(a, b):
    """{"hz": between the carriers, "tone": between the tones or None, "why": what else is alike, "rises": they come on alike}, or None if they are not alike."""
    hz = abs(a["hz"] - b["hz"])
    if hz > FAR:
        return None
    s, (t, d) = settling(a["start"], b["start"]), tones(a["tone"], b["tone"])
    if s < 0 or t < 0 or hz > (FAR if s or t else NEAR):
        return None
    return {"hz": hz, "tone": d, "why": ["tone"] * (t > 0) + ["start"] * (s > 0), "rises": rises(a.get("key"), b.get("key"))}


def best(all):
    return min(all, key=lambda d: (not d["why"], d["hz"]), default=None)


class Stations:
    """stations.db: every transmission heard directly, for KEEP_DAYS, and the stations they are put down to, for good. A station has a
    number, which gives its icon on the page, and the callsign only if the user said so: what is heard in the sound can be the other
    station's, or a recording that is played."""
    DRIFT = 2                                               # hours: how old the last one may be that shows where a carrier has drifted to
    KEEP_DAYS, KEYS = 90, ("time", "channel", "seconds", "db", "hz", "rms", "start", "tone", "quiet", "spectrum", "key")

    def __init__(self, folder):
        self.lock, self.day, self.path, self.now = threading.RLock(), "", os.path.join(folder, "stations.db"), None
        with self.use() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS stations (n INTEGER PRIMARY KEY, first TEXT NOT NULL, last TEXT NOT NULL, count INTEGER NOT NULL, call TEXT, print TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS transmissions (id INTEGER PRIMARY KEY, time TEXT NOT NULL, channel TEXT NOT NULL, station INTEGER, sure INTEGER NOT NULL,
                marked INTEGER NOT NULL DEFAULT 0, alike TEXT, print TEXT NOT NULL, UNIQUE (time, channel));
            CREATE INDEX IF NOT EXISTS by_station ON transmissions (station, time);
            CREATE TABLE IF NOT EXISTS calls (id INTEGER NOT NULL, call TEXT NOT NULL, PRIMARY KEY (id, call));
            CREATE TABLE IF NOT EXISTS starts (time TEXT NOT NULL, channel TEXT NOT NULL, iq BLOB NOT NULL, PRIMARY KEY (time, channel));""")
        self.empty = not self.rows("SELECT 1 FROM stations LIMIT 1")
        self.marks = self.marked()

    @contextlib.contextmanager
    def use(self):
        """The database, open only as long as it is needed; all or nothing is written."""
        with self.lock:
            if self.now:                                    # within another use
                yield self.now
                return
            self.now = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            self.now.row_factory = sqlite3.Row
            try:
                with self.now:
                    yield self.now
            finally:
                self.now.close()
                self.now = None

    def rows(self, sql, *v):
        with self.use() as db:
            return db.execute(sql, v).fetchall()

    def marked(self):
        return {(r["time"], r["channel"]): json.loads(r["print"]) for r in self.rows("SELECT * FROM transmissions WHERE marked")}

    def has(self, e):
        return (e.get("time"), e.get("channel")) in self.marks

    def like(self, p):
        """The marked one nearest to p, as apart() with its time and channel, or None."""
        return best([dict(d, time=m["time"], channel=m["channel"]) for k, m in self.marks.items() if k != (p["time"], p["channel"]) for d in [apart(m, p)] if d])

    def fits(self, p):
        """[apart() with "n"] of the stations that p can be of. A carrier drifts, V17's by 170 Hz in an afternoon, so p may also be within NEAR of the last
        one that was surely of the station, unless its tone or start speaks against the first."""
        cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.mktime(time.strptime(p["time"], "%Y-%m-%d %H:%M:%S")) - 3600 * self.DRIFT))
        last = {r["station"]: json.loads(r["print"]) for r in self.rows("SELECT station, print, max(time) FROM transmissions WHERE sure AND time BETWEEN ? AND ? GROUP BY station", cut, p["time"])}
        out = []
        for r in self.rows("SELECT n, print FROM stations"):
            first, now = json.loads(r["print"]), last.get(r["n"])
            both = [apart(first, p)]
            if now and abs(now["hz"] - p["hz"]) <= NEAR and settling(first["start"], p["start"]) >= 0 and tones(first["tone"], p["tone"])[0] >= 0:
                both.append(apart(now, p))
            d = best([d for d in both if d])
            if d:
                out.append(dict(d, n=r["n"]))
        return out

    def add(self, e):
        """A new transmission, a line of prints.jsonl. Returns (station, sure). If only the carrier is alike it is not sure, and None if that
        fits two and not just one of them comes on alike; if nothing is, it is a new station."""
        p = {k: e.get(k) for k in self.KEYS}
        with self.use() as db:
            old = self.rows("SELECT station, sure FROM transmissions WHERE time = ? AND channel = ?", p["time"], p["channel"])
            if old:
                return old[0]["station"], bool(old[0]["sure"])
            all = self.fits(p)
            good = [d for d in all if d["why"]]
            some = all if len(all) == 1 else [d for d in all if d["rises"]]
            n, sure = best(good)["n"] if good else some[0]["n"] if len(some) == 1 else None, bool(good or not all)
            if not all:
                n = db.execute("INSERT INTO stations (first, last, count, print) VALUES (?, ?, 0, ?)", (p["time"], p["time"], json.dumps(p))).lastrowid
            if n:
                db.execute("UPDATE stations SET count = count + 1, first = min(first, ?), last = max(last, ?) WHERE n = ?", (p["time"], p["time"], n))
            alike = self.like(p)
            db.execute("INSERT INTO transmissions (time, channel, station, sure, alike, print) VALUES (?, ?, ?, ?, ?, ?)",
                            (p["time"], p["channel"], n, sure, alike and json.dumps(alike), json.dumps(p)))
            if self.day != p["time"][:10]:                  # once a day; the counts of the stations stay
                self.day = p["time"][:10]
                cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * self.KEEP_DAYS))
                db.execute("DELETE FROM transmissions WHERE time < ? AND NOT marked", (cut,))
                db.execute("DELETE FROM calls WHERE id NOT IN (SELECT id FROM transmissions)")
        return n, sure

    def keep(self, p, parts):
        """The I and Q of its start as it came, in case a better comparison is found: of stations as long as the transmission, of repeaters for 10 days.
        For each part 4 bytes, part, shift and 2 of the block, and 1280 bytes, see src/keyup.h."""
        if not parts:
            return
        iq = b"".join(bytes((part, shift, block & 255, block >> 8 & 255)) + b for block, part, shift, b in sorted(parts))
        with self.use() as db:
            db.execute("INSERT OR IGNORE INTO starts VALUES (?, ?, ?)", (p["time"], p["channel"], iq))
            cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * 10))
            db.execute("DELETE FROM starts WHERE time < ? AND (time, channel) NOT IN (SELECT time, channel FROM transmissions)", (cut,))

    def mark(self, when, channel, on):
        """As interference, or not. Returns what is wrong, or None."""
        with self.use() as db:
            if not db.execute("UPDATE transmissions SET marked = ? WHERE time = ? AND channel = ?", (on, when, channel)).rowcount:
                return "This transmission is no longer known, or was heard through a repeater."
            self.marks = self.marked()
            for r in self.rows("SELECT id, print FROM transmissions"):
                d = self.like(json.loads(r["print"]))
                db.execute("UPDATE transmissions SET alike = ? WHERE id = ?", (d and json.dumps(d), r["id"]))

    def heard(self, when, channel, calls):
        """The callsigns in the transcript of this transmission; again after a correction."""
        with self.use() as db:
            for r in self.rows("SELECT id FROM transmissions WHERE time = ? AND channel = ?", when, channel):
                db.execute("DELETE FROM calls WHERE id = ?", (r["id"],))
                db.executemany("INSERT OR IGNORE INTO calls VALUES (?, ?)", [(r["id"], c) for c in calls])

    def name(self, n, call):
        """The callsign that the user gives a station, None: none. Returns what is wrong, or None."""
        call = call and re.sub(r"[\s-]", "", call).upper()
        if call and not re.fullmatch(r"(?=.*[0-9])[A-Z0-9]{3,8}(/[A-Z0-9]{1,4})?", call):
            return "This is not a callsign."
        with self.use() as db:
            if not db.execute("UPDATE stations SET call = ? WHERE n = ?", (call or None, n)).rowcount:
                return "This station is no longer known."

    def forget(self, n):
        """Deletes a station and its transmissions. Returns what is wrong, or None."""
        with self.use() as db:
            if self.rows("SELECT 1 FROM transmissions WHERE station = ? AND marked", n):
                return "One of its transmissions is marked: take the mark away first."
            if not db.execute("DELETE FROM stations WHERE n = ?", (n,)).rowcount:
                return "This station is no longer known."
            db.execute("DELETE FROM transmissions WHERE station = ?", (n,))
            db.execute("DELETE FROM calls WHERE id NOT IN (SELECT id FROM transmissions)")

    def shown(self):
        """One line for each station, the one heard last first. n None: transmissions that fit several."""
        out = {r["n"]: {"n": r["n"], "call": r["call"], "first": r["first"], "last": r["last"], "count": r["count"], "unsure": 0, "marked": 0, "like": 0, "channels": [], "calls": [],
                        "hz": json.loads(r["print"])["hz"], "tone": (json.loads(r["print"])["tone"] or [None])[0]} for r in self.rows("SELECT * FROM stations")}
        for r in self.rows("""SELECT station, count(*) AS count, sum(NOT sure) AS unsure, sum(marked) AS marked, min(time) AS first, max(time) AS last,
                              sum(alike LIKE '%"why": ["%') AS alike, group_concat(DISTINCT channel) AS channels FROM transmissions GROUP BY station"""):
            s = out.setdefault(r["station"], {"n": None, "call": None, "first": r["first"], "last": r["last"], "count": r["count"], "calls": [], "hz": None, "tone": None})
            s.update(unsure=r["unsure"], marked=r["marked"], like=r["alike"] or 0, channels=sorted(r["channels"].split(",")))
        for r in self.rows("SELECT station, call, count(*) AS count FROM calls JOIN transmissions USING (id) GROUP BY station, call ORDER BY count DESC, call"):
            if len(out[r["station"]]["calls"]) < 5:
                out[r["station"]]["calls"].append([r["call"], r["count"]])
        return sorted(out.values(), key=lambda s: s["last"], reverse=True)

    def transmissions(self, n, recordings, most=300):
        """Of one station (None: that fit several), newest first."""
        ids, said = {(r["time"], r["channel"]): r["id"] for r in recordings}, {}
        rows = self.rows("SELECT * FROM transmissions WHERE station IS ? ORDER BY time DESC LIMIT ?", n, most)
        for r in self.rows("SELECT calls.id, call FROM calls JOIN transmissions USING (id) WHERE station IS ? ORDER BY call", n):
            said.setdefault(r["id"], []).append(r["call"])
        out = []
        for r in rows:
            p = json.loads(r["print"])
            out.append({"time": r["time"], "channel": r["channel"], "seconds": p["seconds"], "db": p["db"], "hz": p["hz"], "tone": p["tone"] and p["tone"][0], "sure": bool(r["sure"]),
                        "marked": bool(r["marked"]), "like": r["alike"] and json.loads(r["alike"]), "calls": said.get(r["id"], []), "id": ids.get((r["time"], r["channel"]))})
        return out
