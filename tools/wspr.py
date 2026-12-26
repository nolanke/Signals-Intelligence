"""What the 50 bits of a WSPR message say. After wsprd_utils.c and nhash.c of WSJT-X (GPL v3,
Copyright (C) 2001-2018 by Joe Taylor, K1JT, and Steven Franke, K9AN; the hash is by Bob Jenkins, public domain)."""
A = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ "


def hashed(call):
    """The 15 bits that stand for a callsign too long to be sent with its locator."""
    m = 0xFFFFFFFF
    rot = lambda x, k: (x << k | x >> 32 - k) & m
    d = call.encode("ascii").ljust(12, b"\0")            # 12 characters at most
    a, b, c = ((0xDEADBEEF + len(call) + 146 + int.from_bytes(d[i:i + 4], "little")) & m for i in (0, 4, 8))
    c = ((c ^ b) - rot(b, 14)) & m
    a = ((a ^ c) - rot(c, 11)) & m
    b = ((b ^ a) - rot(a, 25)) & m
    c = ((c ^ b) - rot(b, 16)) & m
    a = ((a ^ c) - rot(c, 4)) & m
    b = ((b ^ a) - rot(a, 14)) & m
    return ((c ^ b) - rot(b, 24)) & 32767


def _call(n):
    """The 28 bits as six characters, or None."""
    if n >= 262177560:                                  # 37 * 36 * 10 * 27^3
        return None
    c = ""
    for _ in range(3):
        c, n = A[10 + n % 27] + c, n // 27
    c, n = A[n % 10] + c, n // 10
    return A[n // 36] + A[n % 36] + c


def _plain(c):
    """A callsign without its spaces, or None if they are in the wrong places."""
    s = c.strip()
    return s if s and " " not in s and any(x.isalpha() for x in s) and c[1] != " " else None


def unpack(v, known=()):
    """(callsign, locator, dBm) of a message, v being its 50 bits; None if no station can have sent it.
    A long callsign comes without its locator, in the next message the locator (6 characters) comes with only
    a hash: known are the callsigns to look for it in, and it is "" if it is not among them."""
    c, m = _call(v >> 22), v & 0x3FFFFF
    n, kind = m >> 7, (m & 127) - 64
    if c is None:
        return None
    if kind < 0:
        dbm, grid = -kind - 1, c[5] + c[:5]
        if dbm > 60 or dbm % 10 not in (0, 3, 7) or not (grid[:2].isalpha() and grid[:2] <= "RR" and grid[2:4].isdigit()):
            return None
        if grid[4:] != "  " and not (grid[4:].isalpha() and max(grid[4:]) <= "X"):
            return None
        return next((k for k in known if hashed(k) == n), ""), grid[:4] + grid[4:].strip().lower(), dbm
    c = _plain(c)
    if c is None or kind > 62:
        return None
    if kind % 10 in (0, 3, 7):
        if n >= 32400:
            return None
        lon, lat = 179 - n // 180, n % 180
        return c, chr(65 + lon // 10) + chr(65 + lat // 10) + str(lon % 10) + str(lat % 10), kind
    more = kind % 10 - (7 if kind % 10 > 7 else 3 if kind % 10 > 3 else 0)
    n += 32768 * (more - 1)
    if n < 60000:                                       # 1 to 3 characters in front
        p = (A[n // 1369] if n // 1369 < 37 else "?") + A[n // 37 % 37] + A[n % 37]
        p = p.lstrip()
        return (p + "/" + c, "", kind - more) if p and " " not in p and "?" not in p else None
    n -= 60000
    if n > 125:
        return None
    return c + "/" + (A[n] if n < 36 else str(n - 26)), "", kind - more
