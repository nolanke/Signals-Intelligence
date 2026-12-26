"""Export for evidence or reports: a ZIP with a page to read or print, the recordings,
the same as tables, and a list of SHA-256 sums, by which anybody can check that no
file was changed after the export. Used by web/server.py, /api/export."""
import csv, hashlib, html, io, json, os, tempfile, time, zipfile

STYLE = """body{font:14px/1.45 system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#191919}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:26px 0 6px}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;vertical-align:top;padding:5px 10px 5px 0;border-bottom:1px solid #ccc}th{border-color:#777}
.n{text-align:right;white-space:nowrap}.t{white-space:nowrap}small{color:#555}code{font-size:11px;overflow-wrap:anywhere}
dl{display:grid;grid-template-columns:max-content 1fr;gap:3px 16px;margin:12px 0}dt{color:#555}dd{margin:0}
@media print{body{margin:0;max-width:none}tr{break-inside:avoid}a{color:inherit;text-decoration:none}}
img{max-width:100%;height:auto}"""


def seconds(t):
    return time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))


def utc(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds(t)))


def cell(v):
    """What came by radio must not become a formula in a spreadsheet."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def table(head, rows):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(head)
    w.writerows([[cell(v) for v in r] for r in rows])
    return ("\ufeff" + f.getvalue()).encode()           # so that Excel reads the accents


def choose(log, start, end, channel=""):
    """Recordings that began from start to end, "YYYY-MM-DD HH:MM:SS" as in the log."""
    with log.lock:
        return [dict(e) for e in log.entries if start <= e["time"] <= end and channel in ("", e["channel"])]


def spoken(path):
    """(text, the computer's own text if a person corrected it); None: not transcribed."""
    try:
        with open(path[:-4] + ".json", encoding="utf-8") as f:
            d = json.load(f)
        first = d.get("first")
        return d.get("text"), first.get("text") if isinstance(first, dict) else first
    except (OSError, ValueError, AttributeError):
        return None, None


def build(log, start, end, channel="", note="", places=None, now=None):
    """Writes the ZIP to a temporary file, which the caller deletes. Returns its path."""
    now, places = now or time.time(), places or {}
    station, sums = log.ft8.reporter.station or {}, []
    h = lambda v: html.escape(str(v))
    data = [("FT8", "ft8.csv", log.ft8, ("from", "to", "grid", "snr", "hz", "text")), ("MSK144", "msk144.csv", log.msk, ("from", "to", "grid", "snr", "hz", "text")), ("WSPR", "wspr.csv", log.wspr, ("from", "grid", "dbm", "snr", "hz", "drift")), ("CW", "cw.csv", log.cw, ("mhz", "wpm", "snr", "seconds", "text")),
            ("APRS and ISS packets", "packets.csv", log.packets, ("mhz", "from", "path", "info")),
            ("Digital voice and calls", "digital.csv", log.digital, ("channel", "mhz", "mode")),
            ("Packets on 144.950 MHz", "packets-144950.csv", log.qpsk, ("from", "to", "kind", "info"))]
    fd, path = tempfile.mkstemp(suffix=".zip", prefix="export-")
    try:
        with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            def put(name, b):
                z.writestr(name, b)
                sums.append((hashlib.sha256(b).hexdigest(), name))
            rows, lines, missing = [], [], 0
            tuned = lambda e: " and ".join("%+d Hz" % v for v in e.get("tuned", [])) + ("" if e.get("tuned_sure", True) else " (not certain)")
            for e in sorted(choose(log, start, end, channel), key=lambda e: e["time"]):
                wav = os.path.join(log.folder, e["file"])
                name, digest = "audio/" + os.path.basename(wav), hashlib.sha256()
                try:
                    with open(wav, "rb") as a, z.open(zipfile.ZipInfo(name, time.strptime(e["time"], "%Y-%m-%d %H:%M:%S")[:6]), "w") as o:
                        for b in iter(lambda: a.read(1 << 18), b""):
                            digest.update(b)
                            o.write(b)
                except OSError:                         # deleted a moment ago
                    missing += 1
                    continue
                sums.append((digest.hexdigest(), name))
                text, first = spoken(wav)
                shown = []
                for i, p in enumerate(e.get("pictures") or []):
                    try:
                        with open("%s_%d.png" % (wav[:-4], i + 1), "rb") as a:
                            b = a.read()
                    except OSError:
                        continue
                    shown.append(("pictures/%s_%d.png" % (os.path.basename(wav)[:-4], i + 1), p))
                    put(shown[-1][0], b)
                place = places.get(e["channel"], e["place"])
                rows.append([e["time"], utc(e["time"]), e["channel"], "%.4f" % e["mhz"], place, e["seconds"], e["db"],
                             text or "", "yes" if first is not None else "", first or "", name, digest.hexdigest(), tuned(e), " ".join(s[0] for s in shown), " ".join("%.1f" % v for v in e.get("ctcss", [])), " ".join(e.get("dcs", [])), " ".join(e.get("dtmf", [])), e.get("carrier", "")])
                said = h(text) if text else "<small>%s</small>" % ("No words recognised" if text == "" else "Not transcribed")
                if e.get("pictures"):
                    said = "".join('<a href="%s"><img src="%s" alt="SSTV picture"></a><br><small>SSTV picture, %s, %d of %d lines, from %s</small><br>'
                                   % (h(f), h(f), h(p["mode"]), p["h"], p["of"], h(p["time"])) for f, p in shown) or "<small>The picture is missing</small>"
                if first is not None:
                    said += "<br><small>Corrected by a person. The computer had written: %s</small>" % h(first or "nothing")
                lines.append('<tr><td class="t">%s<br><small>%s UTC</small></td><td>%s<br><small>%.4f MHz<br>%s</small></td><td class="n">%s s</td><td class="n">%s dB</td>'
                             '<td>%s<br><a href="%s">%s</a><br><code>SHA-256 %s</code></td></tr>'
                             % (h(e["time"]), h(utc(e["time"])), h(e["channel"]), e["mhz"], h(place) + (h("; tuned " + tuned(e)) if "tuned" in e else "") + ("; CTCSS tone %s Hz" % " and ".join("%.1f" % v for v in e["ctcss"]) if "ctcss" in e else "") + h("".join("; %s %s" % (k.upper(), ", ".join(e[k])) for k in ("dcs", "dtmf") if k in e)) + ("; carrier %+d Hz" % e["carrier"] if "carrier" in e else ""), h(e["seconds"]), h(e["db"]), said, h(name), h(name), digest.hexdigest()))
            put("recordings.csv", table(["time_local", "time_utc", "channel", "mhz", "place", "seconds", "level_db", "text", "corrected_by_a_person", "text_by_computer", "file", "sha256", "tuned_off_channel", "pictures", "ctcss_hz", "dcs", "dtmf", "carrier_off_hz"], rows))
            more = []
            for title, name, rec, keys in data if not channel else ():
                got = [e for e in reversed(rec.newest(1000000)) if start <= e["time"] <= end]
                if not got:
                    continue
                put(name, table(["time_local", "time_utc"] + list(keys), [[e["time"], utc(e["time"])] + [e[k] for k in keys] for e in got]))
                more.append("<h2>%s: %d</h2><table><tr><th>Time, UTC</th>%s</tr>%s</table>" % (h(title), len(got), "".join("<th>%s</th>" % h(k) for k in keys), "".join(
                    '<tr><td class="t">%s</td>%s</tr>' % (h(utc(e["time"])), "".join("<td>%s</td>" % h(e[k]) for k in keys)) for e in got)))
            zone = time.strftime("%z", time.localtime(seconds(start)))
            facts = [("Reference", note)] if note else []
            facts += [("Period", "%s to %s local time (UTC%s:%s)" % (start, end, zone[:3], zone[3:])), ("", "%s to %s UTC" % (utc(start), utc(end))),
                      ("Channels", channel or "All"), ("Recordings", "%d, %.0f s in all" % (len(rows), sum(r[5] for r in rows)))]
            if station:
                facts.append(("Station", "%s, locator %s" % (station["callsign"], station["locator"])))
            facts += [("Receiver", "RTL-SDR dongle on a 2 m antenna, TMS320C6472 signal processor"),
                      ("Exported", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + " local time")]
            if missing:
                facts.append(("Not included", "%d recordings that could not be read" % missing))
            page = (('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>2 m band report</title><style>%s</style></head><body>'
                "<h1>2 m band report</h1><dl>%s</dl><h2>Recordings</h2>%s%s<h2>How this was made, and its limits</h2><ul>"
                "<li>Times are those of the receiving PC's clock when a transmission began.</li>"
                "<li>The recordings are made for listening, not raw radio samples: tones below 300 Hz and parts with only Morse identification or tones were taken out, the "
                "volume was evened, and stations closer than the filters allow can be mixed. Length is what was kept.</li>"
                "<li>SSTV pictures are decoded by a program from the sound beside them. Noise and fading leave wrong colours and lines; a picture does not prove who sent it.</li>"
                "<li>Levels are in dB under the receiver's largest signal. They are not calibrated field strengths.</li>"
                "<li>Frequencies are those of the channel. They are not a measurement of the transmitter. "
                "SSB voice is tuned by a program, usually within 30 Hz; the offset it chose is given.</li>"
                "<li>Texts are written by a computer and contain mistakes, callsigns above all. Listen to the recording before relying on one.</li>"
                "<li>A callsign that was heard does not prove who was speaking or from where.</li>"
                "<li>SHA256SUMS.txt lists a check sum of every file in this export. It shows that a file was not changed after the export, not how it came about before it."
                " To check: <code>Get-FileHash file</code> on Windows, <code>sha256sum -c SHA256SUMS.txt</code> elsewhere.</li></ul></body></html>")
                % (STYLE, "".join("<dt>%s</dt><dd>%s</dd>" % (h(a), h(b)) for a, b in facts),
                   "<table><tr><th>Time</th><th>Channel</th><th class=\"n\">Length</th><th class=\"n\">Level</th><th>What was said, and the file</th></tr>%s</table>" % "".join(lines) if lines else "<p>None in this period.</p>",
                   "".join(more)))
            put("report.html", page.encode())
            z.writestr("SHA256SUMS.txt", "".join("%s  %s\n" % s for s in sums))
        return path
    except BaseException:
        os.remove(path)
        raise
