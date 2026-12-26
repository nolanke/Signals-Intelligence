"""Which transmissions come from the same transmitter, by their fingerprints (calls.fingerprint()), and those that the user has
marked as interference. A match is a reason to look closer, never a proof: two radios can be alike. It works only for a
station received directly. On a repeater's output it is always the repeater that is measured, so those are left out.
The sound does not count: it can be a bare carrier, noise or music. Nor does another CTCSS tone, or none: every repeater wants its own."""
import json, os, re, threading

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


def apart(a, b):
    """{"hz": between the carriers, "tone": between the tones or None, "why": what else is alike}, or None if they are not alike."""
    hz, s, (t, d) = abs(a["hz"] - b["hz"]), settling(a["start"], b["start"]), tones(a["tone"], b["tone"])
    if s < 0 or t < 0 or hz > (FAR if s or t else NEAR):
        return None
    return {"hz": hz, "tone": d, "why": ["tone"] * (t > 0) + ["start"] * (s > 0)}


def best(all):
    return min(all, key=lambda d: (not d["why"], d["hz"]), default=None)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(path, v):
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(v, f)
    os.replace(path + ".new", path)


class Known:
    """The marked ones, kept until the user takes the mark away, and the stations: numbers for the icons on the page."""
    KEYS = ("time", "channel", "seconds", "db", "hz", "rms", "start", "tone")

    def __init__(self, folder):
        self.path, self.lock, self.seen = os.path.join(folder, "interference.json"), threading.Lock(), {}
        self.list = [{k: e[k] for k in self.KEYS} for e in load(self.path)]
        self.names = os.path.join(folder, "stations.json")
        self.stations = load(self.names)                    # as a line of prints.jsonl, the first of each, and "n"

    def station(self, e):
        """(number, sure) for a new transmission e. If only the carrier is alike it is not sure, and None if that fits two; if nothing is, it gets
        a new number."""
        with self.lock:
            all = [dict(d, n=s["n"]) for s in self.stations for d in [apart(s, e)] if d]
            good = [d for d in all if d["why"]]
            sure = bool(good or not all)
            n = best(good)["n"] if good else max([s["n"] for s in self.stations], default=0) + 1 if not all else all[0]["n"] if len(all) == 1 else None
            if not all:
                self.stations = self.stations + [dict({k: e[k] for k in self.KEYS}, n=n)]
            for s in self.stations:
                if s["n"] == n:
                    s["last"] = max(s.get("last", ""), e["time"])
            save(self.names, self.stations)
            return n, sure

    def has(self, e):
        return any(m["time"] == e["time"] and m["channel"] == e["channel"] for m in self.list)

    def mark(self, e, on):
        """e: a line of prints.jsonl."""
        with self.lock:
            new = [m for m in self.list if (m["time"], m["channel"]) != (e["time"], e["channel"])] + ([{k: e[k] for k in self.KEYS}] if on else [])
            save(self.path, new)
            self.list, self.seen = new, {}

    def like(self, e):
        """The marked one nearest to e, as apart() with its time and channel, or None."""
        marks, seen, key = self.list, self.seen, (e["time"], e["channel"])
        if key not in seen:
            seen[key] = best([dict(d, time=m["time"], channel=m["channel"]) for m in marks if (m["time"], m["channel"]) != key for d in [apart(m, e)] if d])
        return seen[key]

    def shown(self, prints, recordings, n=200):
        """prints and recordings: newest first. The newest n heard directly, and all older ones that are marked or alike."""
        ids, out = {(r["time"], r["channel"]): r["id"] for r in recordings}, []
        old = [m for m in reversed(self.list) if not any((m["time"], m["channel"]) == (p["time"], p["channel"]) for p in prints)]
        for p in [p for p in prints if direct(p["channel"])] + old:
            marked, like = self.has(p), self.like(p)
            if len(out) < n or marked or like:
                out.append({"time": p["time"], "channel": p["channel"], "seconds": p["seconds"], "db": p["db"], "hz": p["hz"], "tone": p["tone"] and p["tone"][0],
                            "station": p.get("station"), "marked": marked, "like": like, "id": ids.get((p["time"], p["channel"]))})
        return out
