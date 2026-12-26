"""Finds the terms of the watch list in transcripts, such as IRTS (Irish Radio
Transmitters Society) or a callsign, and emails those transcripts, with the
recordings, to the user, through the user's own Gmail account.

    py -3.13 tools/mentions.py --setup      asks for a Gmail app password (made at
                                            https://myaccount.google.com/apppasswords)

watch.json in the recordings folder is the list: ["IRTS", ...]; read at the start.
mail.json in the recordings folder (%LOCALAPPDATA%\\C6472-radio) holds the address
and the password, encrypted for this Windows user. outbox.json there holds what is
not sent yet, so nothing is lost while there is no password or no network."""
import ctypes, difflib, getpass, json, os, re, smtplib, ssl, subprocess, sys, threading, time
from email.message import EmailMessage

SERVER = ("smtp.gmail.com", 587)
LARGEST = 17 << 20                                          # bytes of sound in one email; Gmail takes 25 MB, encoded
KEEP = 10 * 86400                                           # s: as long as the recordings
SOON = 3 * 3600                                             # s: later, a notice of opening.py is of no use


SPELL = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "alpha|alfa bravo charlie delta echo foxtrot|fox golf|gulf hotel india|indian juliet|juliett kilo lima mike november oscar papa quebec romeo sierra "
    "tango uniform victor whiskey|whisky x-?ray yankee zulu").split()))
SPELL.update(zip("0123456789", ("zero one|1st|first two|2nd|second three|3rd|third four|4th|fourth five|5th|fifth six|6th|sixth "
                                "seven|7th|seventh eight|8th|eighth nine|niner|9th|ninth").split()))
GAP = r"[\W_]{0,3}"


def pattern(term):
    """A callsign or abbreviation (capitals and digits) is also found when spelled
    out: E.I.5, Echo India 5. Any other term is found as it is, in either case."""
    if re.fullmatch(r"[A-Z0-9]{2,8}", term):
        p = GAP.join("(?:%s|%s)" % (c, SPELL[c]) for c in term)
        if term.startswith("EI"):                           # Whisper also writes Echo India as "Echo in"
            p = "(?:%s|echo in(?: year)?|indian?)" % GAP.join("(?:%s|%s)" % (c, SPELL[c]) for c in "EI") + GAP + \
                GAP.join("(?:%s|%s)" % (c, SPELL[c]) for c in term[2:])
    else:
        p = r"\W+".join(re.escape(w) for w in term.split())
    if term == "IRTS":
        p += r"|Irish Radio Transmitters"
    return re.compile(r"\b(?:%s)\b" % p, re.I)


def terms(folder):
    """The watch list: watch.json in the recordings folder, ["IRTS", ...]."""
    t = _read(os.path.join(folder, "watch.json"), None)
    t = [x.strip() for x in t if isinstance(x, str) and x.strip()] if isinstance(t, list) else ["IRTS"]
    return {x: pattern(x) for x in t}


def hits(words, watch):
    """What a transcript's [start, end, word] mention: {term: numbers of the words}."""
    text, at = "", []
    for w in words:
        at.append(len(text))
        text += w[2] + " "
    out = {}
    for term, p in watch.items():
        k = {i for m in p.finditer(text) if not m.group().endswith(" in")       # "EI0 in Dublin" is not EI0IN
             for i, a in enumerate(at) if a < m.end() and a + len(words[i][2]) > m.start()}
        if k:
            out[term] = sorted(k)
    return out


# Prefix, digit, two or three letters; no prefix begins with Q or a lone other letter.
# Not XN: on V17 it was always the X-ray of one station and the November of the next.
CALL = re.compile(r"(?!XN)(?:[BFGIKMNRW]|[A-PR-Z][A-Z]|[2-9][A-Z])[0-9][A-Z]{2,3}")
LETTER = {w: c for c, ws in SPELL.items() for w in ws.replace("x-?ray", "xray|x-ray").split("|")}


def repeater(call, own):
    """The channel's own callsign, from own, if call is that but for one letter; the
    E of EI may be missing too (I0ABD for EI0ABC). Otherwise call."""
    c = "E" + call if re.match("I[0-9]", call) else call
    if c in own:                                            # EI2TRR and EI2TGR share a channel
        return c
    return next((o for o in own if len(o) == len(c) and sum(a != b for a, b in zip(o, c)) <= 1), call)


# What Whisper makes of code words, and Japan and America, which some say for them.
# Taken only after the digit of a callsign being spelled; NAMES only right after it.
ALIKE = dict(lemo="L", leema="L", gause="G", gauss="G", goff="G", dolph="G", brovo="B", gravo="B", juliette="J", japan="J", america="A", tray="X", oskar="O", quebeck="Q", indigo="I")
NAMES = dict(judith="J", judy="J", julia="J", julie="J")
MIKES = ("might", "mike's", "mikes", "mic")                 # only between a letter and a digit: Golf might zero


def callsigns(words, own=(), irish=False):
    """Complete callsigns in a transcript, each once: [[callsign, second it is said,
    as transcribed, sure], ...]. Written ones, EI0ABC, and those spelled in the NATO
    alphabet, Echo India 0, Alpha Bravo Charlie. sure is False if a word only sounds
    like a code word; other words are not guessed: then the callsign is left out.
    own: the callsigns of the channel's repeater, see repeater(). irish: a local
    repeater, where India 0 is Echo India 0 with the start cut off."""
    known = set(LETTER) | set(ALIKE) | set(NAMES)
    words = [[a, b, p] for a, b, w in words for p in
             (w.split("-") if w.count("-") and all(len(x) > 2 and x.strip(" .,").lower() in known for x in w.split("-")) else [w])]
    out, run, at, loose = [], "", [], set()

    def found(call, a, b, sure):
        heard = " ".join(w[2] for w in words[a:b + 1]).replace(" -", "-").strip(" .,;:!?")
        name = repeater(call, own)
        if irish and re.match("I[0-9]", name):
            name, sure = "E" + name, False
        out.append([name, words[a][0], heard, sure])

    def close():
        i = 0
        while run:
            m = CALL.search(run, i)
            if not m:
                break
            i = m.end()
            a, b = at[m.start()], at[i - 1]
            sure = not loose & set(range(a, b + 1))
            if sure or not m.start() or at[m.start() - 1] != a:         # "QO, Oscar 4 ...": not OO4
                found(m.group(), a, b, sure)
        return "", [], set()
    for n, (_, _, word) in enumerate(words):
        w = re.sub(r"(?:'s|/\w+)$", "", word.strip(" .,;:!?()\"-"))
        bare, low, digit = re.sub(r"[\W_]", "", w), w.lower(), re.search("[0-9]", run)
        after = n + 1 < len(words) and words[n + 1][2].strip(" .,-").lower()
        if len(bare) > 3 and CALL.fullmatch(bare.upper()) and bare == bare.upper():
            run, at, loose = close()
            found(bare, n, n, True)
            continue
        c = LETTER.get(low) or (bare if re.fullmatch(r"[A-Z]{1,3}|[A-Z]{0,2}[0-9][A-Z]{0,3}", bare) else "")
        if run.endswith("X") and at[-1] == n - 1 and low in ("ray", "tray") and words[n - 1][2].strip(" .,-").upper() == "X":
            at[-1] = n                                      # X-ray came in two pieces
            if word[-1:] in ".?!":
                run, at, loose = close()
            continue
        if low == "and" and run.endswith("J") and digit and after == "america":
            continue                                        # Japan and America
        if not c and low == "for" and re.fullmatch("[A-Z]{1,2}", run) and after in LETTER and not after.isdigit():
            c = "4"                                         # Kilo Oscar for Alpha
            loose.add(n)
        if not c and low == "in" and run.endswith("E") and after and re.match("[0-9]", after):
            c = "I"                                         # Whisper's "Echo in 4"
        if not c and (digit and (ALIKE.get(low) or run[-1].isdigit() and NAMES.get(low)) or
                      run and not digit and word.strip(" .,").lower() in MIKES and after and re.fullmatch("[0-9]", LETTER.get(after, after))):
            c = ALIKE.get(low) or NAMES.get(low) or "M"
            loose.add(n)
        if not c:
            run, at, loose = close()
            continue
        if re.match("[A-Z]{1,2}[0-9]", c) and digit:        # another one begins
            run, at, loose = close()
        run, at = run + c, at + [n] * len(c)
        # the end of a sentence, or the last three letters in one piece
        if len(bare) > 1 and word[-1:] in ".?!" or len(c) == 3 and c.isalpha():
            run, at, loose = close()
    close()
    best = {}
    for c in out:                                           # each once: the first, or the first sure one
        if c[0] not in best or c[3] and not best[c[0]][3]:
            best[c[0]] = c
    return sorted(best.values(), key=lambda c: c[1])


def retime(old, text):
    """The words of a corrected text, with times: those of the words that stayed, and
    for changed ones the time of what they replace, shared out."""
    new = text.split()
    low = lambda w: re.sub(r"\W", "", w).lower()            # noqa: E731
    out = []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, [low(w[2]) for w in old], [low(w) for w in new], False).get_opcodes():
        if kind == "equal":
            out += [[old[a + i][0], old[a + i][1], new[c + i]] for i in range(d - c)]
        elif d > c:
            t0 = old[a][0] if b > a else old[a - 1][1] if a else 0.0
            t1 = old[b - 1][1] if b > a else old[a][0] if a < len(old) else t0
            step = max(0.0, t1 - t0) / (d - c)
            out += [[round(t0 + i * step, 2), round(t0 + (i + 1) * step, 2), new[c + i]] for i in range(d - c)]
    return out


class _Blob(ctypes.Structure):
    _fields_ = [("n", ctypes.c_uint32), ("p", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name, data):
    """Windows' own encryption: only this user on this PC can read it back."""
    a, b = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), _Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(a), None, None, None, None, 1, ctypes.byref(b)):
        raise OSError("Windows could not encrypt or decrypt the password")
    try:
        return ctypes.string_at(b.p, b.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(b.p, ctypes.c_void_p))


def protect(s):
    return _dpapi("CryptProtectData", s.encode()).hex()


def unprotect(s):
    return _dpapi("CryptUnprotectData", bytes.fromhex(s)).decode()


def _read(path, other):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return other


def _write(path, x):
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(x, f, ensure_ascii=False)
    os.replace(path + ".new", path)


def sound(path):
    """(bytes, "mp3"), or the WAV itself if tools/mp3.py cannot be run."""
    home = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "C6472-whisper")
    try:
        p = subprocess.run([os.path.join(home, "venv", "Scripts", "python.exe"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "mp3.py"), path],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0))
        if p.returncode == 0 and p.stdout:
            return p.stdout, "mp3"
    except (OSError, subprocess.SubprocessError):
        pass
    with open(path, "rb") as f:
        return f.read(), "wav"


def batch(folder, items, sound=sound):
    """The first of them that fit in one email: [(entry, (bytes, kind) or None), ...]."""
    out, size = [], 0
    for e in items:
        path = os.path.join(folder, e["file"])
        try:
            if not os.path.exists(path):
                raise OSError("deleted")
            s = sound(path)
            n = len(s[0])
            if n > LARGEST:
                raise OSError("too long to attach")
            if size + n > LARGEST:
                break
            out.append((e, s))
            size += n
        except OSError:
            out.append((e, None))
    return out


def message(to, parts):
    """One email; parts from batch()."""
    items = [e for e, _ in parts]
    m = EmailMessage()
    m["From"] = m["To"] = to
    e = items[0]
    if "note" in e:
        m["Subject"] = e["note"]
        m.set_content(e["text"])
        return m
    m["Subject"] = "%s mentioned on %s, %s" % (" and ".join(e["terms"]), e["channel"], e["time"][:16]) if len(items) == 1 else \
        "%s mentioned in %d transmissions" % (", ".join(sorted({t for e in items for t in e["terms"]})), len(items))
    m.set_content("\n\n\n".join("%s: %s  %s  %.4f MHz  %s  %.0f s\n%s\n%s" % (
        ", ".join(e["terms"]), e["time"], e["channel"], e["mhz"], e["place"], e["seconds"],
        "" if s else "(Recording not attached: too long or no longer there.)\n", e["text"]) for e, s in parts) +
        "\n\n\nThe text was made by a computer and gets words wrong, callsigns above all.\n")
    for e, s in parts:
        if s:
            m.add_attachment(s[0], maintype="audio", subtype={"mp3": "mpeg"}.get(s[1], s[1]), filename=e["id"] + "." + s[1])
    return m


def login(to, password):
    s = smtplib.SMTP(*SERVER, timeout=60)
    try:
        s.starttls(context=ssl.create_default_context())
        s.login(to, password)
    except BaseException:
        s.close()
        raise
    return s


class Mail:
    def __init__(self, folder, send=None, sound=sound):
        self.folder, self.conf, self.box = folder, os.path.join(folder, "mail.json"), os.path.join(folder, "outbox.json")
        self.watch = terms(folder)
        self.lock, self.send, self.sound = threading.Lock(), send or self._send, sound
        self.sent, self.error, self.new = 0, None, threading.Event()

    @staticmethod
    def _send(to, password, m):
        with login(to, password) as s:
            s.send_message(m)

    def add(self, entry, said):
        """A new transcript. Returns whether it is to be sent."""
        found = list(hits(said["words"], self.watch))
        if not found:
            return False
        e = dict({k: entry[k] for k in ("id", "time", "channel", "mhz", "place", "seconds", "file")}, text=said["text"], terms=found, added=time.time())
        with self.lock:
            box = [x for x in _read(self.box, []) if x["id"] != e["id"]]
            _write(self.box, box + [e])
        self.new.set()
        return True

    def note(self, subject, text):
        """A short notice without a recording. Dropped if it cannot be sent within SOON."""
        now = time.time()
        with self.lock:
            _write(self.box, _read(self.box, []) + [{"id": "note %.3f" % now, "note": subject, "text": text, "added": now}])
        self.new.set()

    def step(self, now=None):
        """Sends what is waiting. Returns the seconds until the next try."""
        with self.lock:
            box = _read(self.box, [])
        items = [e for e in box if (now or time.time()) - e["added"] < (SOON if "note" in e else KEEP)]
        notes = [e for e in items if "note" in e]
        c = _read(self.conf, {})
        if not items or not c.get("password") or not c.get("to"):
            return 30                                       # the password may come at any time
        parts = [(notes[0], None)] if notes else batch(self.folder, items, self.sound)
        try:
            self.send(c["to"], unprotect(c["password"]), message(c["to"], parts))
        except smtplib.SMTPAuthenticationError:
            self.error = "Gmail refused the password"
            return 3600                                     # again and again would lock the account
        except (OSError, ValueError, smtplib.SMTPException) as e:
            self.error = "no connection to the mail server" if isinstance(e, OSError) and not isinstance(e, smtplib.SMTPException) else type(e).__name__
            return 300
        done = {e["id"] for e, _ in parts}
        with self.lock:
            _write(self.box, [e for e in _read(self.box, []) if e["id"] not in done and (now or time.time()) - e["added"] < (SOON if "note" in e else KEEP)])
        self.sent, self.error = self.sent + len(parts), None
        return 5 if len(parts) < len(items) else 30

    def run(self):
        while True:
            wait, was = self.step(), os.path.getmtime(self.conf) if os.path.exists(self.conf) else 0
            end = time.time() + wait
            while time.time() < end:                        # a new password is tried at once
                if (self.new.wait(5) and not self.error) or (os.path.getmtime(self.conf) if os.path.exists(self.conf) else 0) != was:
                    break
                time.sleep(1)
            self.new.clear()

    def state(self):
        """For the page, which others can see: no address."""
        c = _read(self.conf, {})
        return {"what": list(self.watch), "ready": bool(c.get("password") and c.get("to")), "sent": self.sent, "waiting": sum("note" not in e for e in _read(self.box, [])), "error": self.error}


def setup(folder):
    conf = os.path.join(folder, "mail.json")
    c = _read(conf, {})
    to = input("Gmail address%s: " % (" [%s]" % c["to"] if c.get("to") else "")).strip() or c.get("to", "")
    if "@" not in to:
        sys.exit("That is not an email address.")
    print("Make an app password at https://myaccount.google.com/apppasswords (needs 2-Step Verification).")
    password = getpass.getpass("App password, 16 letters (not shown): ").replace(" ", "")
    if not password:
        sys.exit("Nothing changed.")
    try:
        login(to, password).quit()
    except smtplib.SMTPAuthenticationError:
        sys.exit("Gmail refused it. Nothing changed.")
    _write(conf, {"to": to, "password": protect(password)})
    print("Gmail accepted it. The monitor sends what is waiting within a minute.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--setup"]:
        sys.exit(__doc__)
    import radiolog
    setup(radiolog.FOLDER)
