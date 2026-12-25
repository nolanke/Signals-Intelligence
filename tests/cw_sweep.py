"""Decode every CW case with 10 noise seeds on the PC and report exact
matches and the character error rate. Run from the project folder after
build.py cw-test:  py -3.9 tests/cw_sweep.py"""
import os, struct, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import build as B

SEEDS = 10
BIN = os.path.join(ROOT, "build", "cw_sweep.bin")
EXE = os.path.join(ROOT, "build", "cw_sweep.exe")


if B.run(B.host_cc() + ["-std=c89", "-O2", "-Isrc", '-DIMAGE="build/cw_sweep.bin"',
                        "src/cw_main.c", "src/cw.c", "src/kernels.c",
                        "tests/platform_host.c", "-o", EXE]):
    sys.exit("PC build failed")
exact = [0] * len(B.CW_CASES)
errs = [0] * len(B.CW_CASES)
for seed in range(SEEDS):
    with open(BIN, "wb") as f:
        f.write(struct.pack("<4I", B.CW_MAGIC, len(B.CW_CASES), B.CW_RATE, 0))
        for i, c in enumerate(B.CW_CASES):
            v = B.cw_signal(c[0], c[1], c[2], c[3], c[4], c[5], c[6], 5000 + 97 * seed + i)
            f.write(struct.pack("<4I", len(v), B.CW_LISTEN, 0, 0))
            f.write(struct.pack("<%dh" % len(v), *v))
            if len(v) & 1:
                f.write(b"\0\0")
    out = subprocess.run([EXE], cwd=ROOT, stdout=subprocess.PIPE, universal_newlines=True).stdout
    got = dict(l.split(": ", 1) for l in out.splitlines() if l.startswith("CW ") and ": " in l)
    for i, c in enumerate(B.CW_CASES):
        g = got.get("CW %d" % (i + 1), "").strip()
        exact[i] += g == c[0]
        errs[i] += B.edits(c[0], g)
for i, c in enumerate(B.CW_CASES):
    print("case %d: %2d of %d exact, CER %4.1f%%  (%d WPM, %d dB in 500 Hz, fading %d%%, "
          "jitter %d%%, tone %d Hz)" % (i + 1, exact[i], SEEDS, 100.0 * errs[i] / (SEEDS * len(c[0])),
                                        c[1], c[3], c[4] * 100, c[6] * 100, c[2]))
