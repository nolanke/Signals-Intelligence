"""The password of the page. login.json in the recordings folder holds a salted hash
of it, never the password, and the key that signs the cookies. No file: no password.

Set or change it with: py -3.13 web/server.py --set-password (everybody then has to
log in again). guest.json is the same for the public address, with --guest-password."""
import hashlib, hmac, ipaddress, json, os, secrets, threading, time

DAYS, ROUNDS = 30, 300000
TRIES, PAUSE = 5, 60                                        # wrong ones from one address, then s to wait
ALL = 30                                                    # wrong ones in PAUSE from everywhere

PAGE = b"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Signals Intelligence - 2m band</title>
<link rel="icon" href="data:image/svg+xml,%%3Csvg xmlns=%%22http://www.w3.org/2000/svg%%22 viewBox=%%220 0 48 48%%22%%3E%%3Crect width=%%2248%%22 height=%%2248%%22 rx=%%2211%%22 fill=%%22%%2314509e%%22/%%3E%%3Cpath d=%%22M8 40v-5M16 40v-9M24 40V22M32 40v-7M40 40v-4%%22 stroke=%%22%%23fff%%22 stroke-width=%%224.5%%22 stroke-linecap=%%22round%%22/%%3E%%3Ccircle cx=%%2224%%22 cy=%%2221%%22 r=%%223.4%%22 fill=%%22%%23ffd23f%%22/%%3E%%3Cpath d=%%22M17.6 17.2a7.6 7.6 0 0 1 12.8 0M12.6 13a14 14 0 0 1 22.8 0%%22 fill=%%22none%%22 stroke=%%22%%23ffd23f%%22 stroke-width=%%223%%22 stroke-linecap=%%22round%%22/%%3E%%3C/svg%%3E"><style>:root{color-scheme:light dark}.logo{display:block;width:64px;height:64px;margin-bottom:12px}body{font:16px system-ui,sans-serif;display:grid;place-content:center;min-height:90vh;margin:0 20px}
h1{font-size:22px;margin:0 0 14px}form{display:grid;gap:10px;width:min(280px,85vw)}input,button{font:inherit;padding:10px;border-radius:7px;border:1px solid #888}
button{background:#1f6fd0;color:#fff;border:0;cursor:pointer}p{margin:0;min-height:1.4em}</style></head><body><form method="post" action="/login">
<h1><svg class="logo" viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" rx="11" fill="#14509e"/><path d="M8 40v-5M16 40v-9M24 40V22M32 40v-7M40 40v-4" stroke="#fff" stroke-width="4.5" stroke-linecap="round"/><circle cx="24" cy="21" r="3.4" fill="#ffd23f"/><path d="M17.6 17.2a7.6 7.6 0 0 1 12.8 0M12.6 13a14 14 0 0 1 22.8 0" fill="none" stroke="#ffd23f" stroke-width="3" stroke-linecap="round"/></svg>Signals Intelligence - 2m&nbsp;band</h1><label for="p">Password</label><input id="p" name="password" type="password" autocomplete="current-password" required autofocus>
<button>Log in</button><p role="alert">%s</p></form></body></html>"""


def home(address):
    """Is this an address of the home network? Not this PC itself, nor Tailscale's
    ("via ...", or 100.64.0.0/10, which Python does not count as private)."""
    try:
        a = ipaddress.ip_address(address)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ROUNDS).hex()


def set_password(folder, password, name="login"):
    if not password:
        raise ValueError("no password")
    salt, path = secrets.token_hex(16), os.path.join(folder, name + ".json")
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump({"salt": salt, "hash": _hash(password, salt), "key": secrets.token_hex(32)}, f)
    os.replace(path + ".new", path)


class Login:
    def __init__(self, folder, name="login", cookie="monitor", secure=""):
        self.cookie, self.secure = cookie, secure
        self.lock, self.wrong = threading.Lock(), []        # [(time, address)]
        try:
            with open(os.path.join(folder, name + ".json"), encoding="utf-8") as f:
                self.d = json.load(f)
            bytes.fromhex(self.d["salt"] + self.d["hash"] + self.d["key"])
        except FileNotFoundError:
            self.d = None                                   # any other error stops the server: never open by mistake

    def _sign(self, until):
        return hmac.new(bytes.fromhex(self.d["key"]), b"%d" % until, "sha256").hexdigest()

    def allowed(self, cookies):
        """cookies: the header the browser sent."""
        if not self.d:
            return True
        for c in (cookies or "").split(";"):
            name, _, v = c.strip().partition("=")
            until, _, sign = v.partition(".")
            if name == self.cookie and until.isascii() and until.isdigit() and len(until) < 12 and int(until) > time.time() and \
                    hmac.compare_digest(sign.encode(), self._sign(int(until)).encode()):
                return True
        return False

    def enter(self, address, password):
        """(cookie, None) or (None, what to tell)."""
        with self.lock:                                     # one at a time: guessing must not load this PC
            now = time.time()
            self.wrong = [w for w in self.wrong if now - w[0] < PAUSE]
            if len(self.wrong) >= ALL or sum(w[1] == address for w in self.wrong) >= TRIES:
                return None, "Too many wrong passwords. Wait a minute."
            if not self.d or not hmac.compare_digest(_hash(password, self.d["salt"]), self.d["hash"]):
                self.wrong.append((now, address))
                return None, "Wrong password."
        until = int(now) + DAYS * 86400
        return "%s=%d.%s; Max-Age=%d; Path=/; HttpOnly; SameSite=Lax%s" % (self.cookie, until, self._sign(until), DAYS * 86400, self.secure), None
