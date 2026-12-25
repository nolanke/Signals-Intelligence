"""SSTV pictures in a recording, as PNG files. The decoding is MMSSTV's: tools/sstv_rx.cpp,
built with build.py sstv. Used by radiolog.py. Standard library only."""
import os, struct, subprocess, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAM = os.path.join(ROOT, "build", "sstv_rx.exe" if os.name == "nt" else "sstv_rx")


def ready():
    return os.path.exists(PROGRAM)


def pictures(pcm, rate):
    """Pictures in bytes of 16-bit samples: [{"mode", "w", "h", "of", "at", "seconds", "sync", "header"}, RGB].
    h: lines received, of: lines of the whole picture, at: seconds from the start, sync: % of the lines with a
    sync pulse, header: False if the beginning was missed."""
    p = subprocess.run([PROGRAM, str(rate)], input=pcm, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0))
    if p.returncode:
        raise OSError("the picture decoder stopped with %d" % p.returncode)
    out, d, i = [], p.stdout, 0
    while i < len(d):
        n = d.index(b"\n", i)
        mode, w, h, of, at, sec, sync, header = d[i:n].decode().split("\t")
        w, h, i = int(w), int(h), n + 1
        out.append(({"mode": mode, "w": w, "h": h, "of": int(of), "at": float(at), "seconds": float(sec), "sync": int(sync), "header": header == "1"}, d[i:i + 3 * w * h]))
        i += 3 * w * h
    return out


def png(w, h, rgb):
    def part(kind, b):
        return struct.pack(">I", len(b)) + kind + b + struct.pack(">I", zlib.crc32(kind + b))
    rows = b"".join(b"\0" + rgb[3 * w * y:3 * w * (y + 1)] for y in range(h))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows, 6)) + part(b"IEND", b"")
