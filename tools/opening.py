"""Is 2 m open? Notices when it reaches much further than usual, from what the monitor hears anyway:
- a station FAR away in FT8 or WSPR. FT8 must be heard twice in the hour, or two such stations: a single
  message can be the trail of a meteor or an aircraft. MSK144 does not count, it is made for meteors.
- the beacon GB3NGI, over the last hour, STRONGER than usual: the middle of all measurements kept (10 days).
One notice for each opening, on the page and by email (mentions.py). openings.jsonl lists them."""
import statistics, time

HOUR, FAR, MOST, STRONGER = 3600, 500, 3500, 8          # s; km; km: further is a wrong decode; dB
LEAST, OVER = 360, 3 * HOUR                             # measurements to know what is usual: 12 h; quiet that ends an opening
FORM = "%Y-%m-%d %H:%M:%S"


def reasons(ft8, wspr, beacon, km, now):
    """What speaks for an opening in the last hour, as text for people; [] if nothing does. The first three are
    lists of entries with their local time, km(locator) gives the distance or None."""
    cut, end = (time.strftime(FORM, time.localtime(t)) for t in (now - HOUR, now + 60))
    far = {}
    for need, entries, name in ((2, ft8, "FT8"), (1, wspr, "WSPR")):
        heard = {}
        for e in entries:
            d = km(e["grid"]) if e["grid"] and e["from"] and cut <= e["time"] <= end else None
            if d and FAR <= d <= MOST:
                heard.setdefault(e["from"], []).append((d, e["grid"], name))
        if sum(map(len, heard.values())) >= need:
            for c, v in heard.items():
                far[c] = max(v + [far[c]] if c in far else v)
    out = ["%s, %s, %d km, in %s" % (c, v[1], v[0], v[2]) for c, v in sorted(far.items(), key=lambda x: -x[1][0])]
    heard = [e for e in beacon if e["heard"]]
    last = [e["db"] for e in heard if cut <= e["time"] <= end]
    if len(heard) >= LEAST and len(last) >= 10:
        up = statistics.median(last) - statistics.median(e["db"] for e in heard)
        if up >= STRONGER:
            out.append("the beacon GB3NGI is %d dB stronger than usual" % round(up))
    return out


class Openings:
    """log: Openings are put there, a Records of time and why. note(subject, text): sends the notice."""
    def __init__(self, log, get, note):
        self.log, self.get, self.note = log, get, note
        self.now, self.last = [], 0.0                   # reasons at the moment; when there were any
        for e in log.newest(1):
            self.last = time.mktime(time.strptime(e["time"], FORM))

    def look(self, now=None):
        now = now or time.time()
        self.now = reasons(*self.get(), now)
        if self.now:
            if now - self.last > OVER:
                self.log.put({"time": time.strftime(FORM, time.localtime(now)), "why": self.now}, now)
                self.note("2 m is open", "2 m reaches further than usual, %s:\n\n%s\n\nOne email is sent for each opening.\n" % (
                    time.strftime("%H:%M", time.localtime(now)), "\n".join("- " + w for w in self.now)))
            self.last = now
        return self.now

    def run(self):
        while True:
            time.sleep(60)
            try:
                self.look()
            except Exception as e:                      # must not end with one bad entry
                print("opening.py: %r" % e, flush=True)

    def state(self):
        return {"now": self.now, "entries": self.log.newest(20)}
