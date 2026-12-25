"""IL2P with trailing CRC, written from the specification (draft v0.6, 16 March 2024,
https://tarpn.net/t/il2p/il2p-specification_draft_v0-6.pdf), not from src/qpsk.c, so that the two
check each other. encode() makes the bytes after the sync word from an AX.25 frame without FCS;
decode() does the reverse without correcting errors. EXAMPLES are those of the specification."""
SYNC = 0xF15E48
HAM = [0x00, 0x71, 0x62, 0x13, 0x54, 0x25, 0x36, 0x47, 0x38, 0x49, 0x5A, 0x2B, 0x6C, 0x1D, 0x0E, 0x7F]
PID = {3: 0x01, 4: 0x06, 5: 0x07, 6: 0x08, 11: 0xCC, 12: 0xCD, 13: 0xCE, 14: 0xCF, 15: 0xF0}
EXAMPLES = [(bytes.fromhex(a), bytes.fromhex(b)) for a, b in (
    ("96826488 8AAEE496 9668908A 946F81", "26574D57F1D2A8F06AF27BAD23BDC07F001D2B"),
    ("86A24040 40406096 9668908A 94FF03F0", "6AEA9CC20111FC141FDA6EF25391BD476C5454"),
    ("96826488 8AAEE496 9668908A 9465B8CF 30313233 34353637 38",
     "26136D028CFEFBE8AA942D6A3443353C699F0C755A38A17FA5DAD8F6EA57373DB12AB0DE44A820D01D5A2B38"))]

EXP, LOG = [0] * 510, [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = EXP[_i + 255] = _x
    LOG[_x] = _i
    _x = _x << 1 ^ (0x11D if _x & 128 else 0)


def mul(a, b):
    return EXP[LOG[a] + LOG[b]] if a and b else 0


def parity(data, n):
    """Remainder of data * x^n over the product of (x - a^0) .. (x - a^(n-1))."""
    g = [1]
    for i in range(n):
        g = [p ^ mul(q, EXP[i]) for p, q in zip(g + [0], [0] + g)]
    r = [0] * n
    for b in data:
        f = b ^ r[0]
        r = [p ^ mul(f, q) for p, q in zip(r[1:] + [0], g[1:])]
    return bytes(r)


def _bits(b):
    return [v >> k & 1 for v in b for k in range(7, -1, -1)]


def _bytes(b):
    return bytes(int("".join(map(str, b[i:i + 8])), 2) for i in range(0, len(b), 8))


def scramble(data):
    s, out = [0] * 5 + [1] * 4, []                      # the figure in the specification
    for v in _bits(data) + [0] * 5:
        f = s[8]
        out.append(s[4] ^ f)
        s = [v ^ f] + s[:4] + [s[4] ^ f] + s[5:8]
    return _bytes(out[5:])


def unscramble(data):
    s, out = [1] * 5 + [0] * 4, []
    for v in _bits(data):
        out.append(s[8] ^ v)
        s = [v] + s[:4] + [s[4] ^ v] + s[5:8]
    return _bytes(out)


def crc(frame):
    c = 0xFFFF
    for b in frame:
        c ^= b
        for _ in range(8):
            c = c >> 1 ^ (0x8408 if c & 1 else 0)
    return c ^ 0xFFFF


def sizes(n):
    k = -(-n // 239)
    return [n // k + (i < n % k) for i in range(k)] if n else []


def header(f):
    """13 bytes and the payload, or None if the frame needs a type 0 header."""
    if len(f) < 15 or f[6] & 1 or not f[13] & 1:        # digipeaters
        return None
    name = [b >> 1 for b in f[:6] + f[7:13]]
    dc, sc, c = f[6] >> 7, f[13] >> 7, f[14]
    if any(not 32 <= b < 96 for b in name) or dc == sc or any(not b & 0x60 == 0x60 for b in (f[6], f[13])):
        return None
    pid, ui, rest = 1, 0, f[15:]
    if not c & 1:                                       # I
        back = {v: k for k, v in PID.items()}
        if not dc or len(f) < 16 or f[15] not in back:
            return None
        pid, ctl, rest = back[f[15]], (c >> 4 & 1) << 6 | c >> 5 << 3 | c >> 1 & 7, f[16:]
    elif c & 3 == 1:                                    # S
        pid, ctl = 0, (c >> 4 & 1) << 6 | c >> 5 << 3 | dc << 2 | c >> 2 & 3
    else:
        op = {0x2F: 0, 0x43: 1, 0x0F: 2, 0x63: 3, 0x87: 4, 0x03: 5, 0xAF: 6, 0xE3: 7}.get(c & 0xEF)
        if op is None:
            return None
        ctl = (c >> 4 & 1) << 6 | op << 3 | dc << 2
        if op == 5:
            back = {v: k for k, v in PID.items()}
            if len(f) < 16 or f[15] not in back:
                return None
            ui, pid, rest = 1, back[f[15]], f[16:]
    h = [b - 32 for b in name] + [(f[6] >> 1 & 15) << 4 | f[13] >> 1 & 15]
    six = [ui] + [pid >> k & 1 for k in (3, 2, 1, 0)] + [ctl >> k & 1 for k in range(6, -1, -1)]
    top = [0, 1] + [len(rest) >> k & 1 for k in range(9, -1, -1)]
    return bytes(b | (six[i] << 6 | top[i] << 7 if i < 12 else 0) for i, b in enumerate(h)), bytes(rest)


def encode(frame, plain=False):
    h, rest = (None if plain else header(frame)) or (None, frame)
    if h is None:                                       # type 0: the whole frame is the payload
        h = bytes([0, 0] + [(len(frame) >> k & 1) << 7 for k in range(9, -1, -1)] + [0])
    s = scramble(h)
    out = s + parity(s, 2)
    for n in sizes(len(rest)):
        s, rest = scramble(rest[:n]), rest[n:]
        out += s + parity(s, 16)
    c = crc(frame)
    return out + bytes(HAM[c >> k & 15] for k in (12, 8, 4, 0))


def decode(b):
    """AX.25 frame, or None if a check fails."""
    if parity(b[:13], 2) != b[13:15]:
        return None
    h = unscramble(b[:13])
    f, at = b"", 15
    for n in sizes(sum((h[2 + i] >> 7) << 9 - i for i in range(10))):
        if len(b) < at + n + 16 or parity(b[at:at + n], 16) != b[at + n:at + n + 16]:
            return None
        f, at = f + unscramble(b[at:at + n]), at + n + 16
    if h[1] >> 7:
        pid, ctl = sum((h[1 + i] >> 6 & 1) << 3 - i for i in range(4)), sum((h[5 + i] >> 6 & 1) << 6 - i for i in range(7))
        pf, ui, r = (ctl >> 6) << 4, h[0] >> 6 & 1, b""
        if pid == 0:
            c, cmd = pf | (ctl >> 3 & 7) << 5 | (ctl & 3) << 2 | 1, ctl >> 2 & 1
        elif pid == 1 or ui:
            c, cmd = pf | [0x2F, 0x43, 0x0F, 0x63, 0x87, 0x03, 0xAF, 0xE3][ctl >> 3 & 7], ctl >> 2 & 1
        else:
            c, cmd = pf | (ctl >> 3 & 7) << 5 | (ctl & 7) << 1, 1
        if pid > 1:
            r = bytes([PID.get(pid, 0)])
        f = bytes(((v & 63) + 32) << 1 for v in h[:6]) + bytes([cmd << 7 | 0x60 | h[12] >> 4 << 1]) + bytes(
            ((v & 63) + 32) << 1 for v in h[6:12]) + bytes([(1 - cmd) << 7 | 0x61 | (h[12] & 15) << 1, c]) + r + f
    c = crc(f)
    return f if b[at:at + 4] == bytes(HAM[c >> k & 15] for k in (12, 8, 4, 0)) else None


if __name__ == "__main__":
    for a, b in EXAMPLES:
        print(encode(a) == b, decode(b) == a)
        if encode(a) != b: print(encode(a).hex(), b.hex(), sep="\n")
    f = EXAMPLES[1][0] + bytes(range(256)) * 2
    print(decode(encode(f)) == f, decode(encode(f, True)) == f)
