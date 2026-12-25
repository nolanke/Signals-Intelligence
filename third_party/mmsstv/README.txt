SSTV receiver and transmitter of MMSSTV (Makoto Mori, JE3HHT, and Nobuyuki Oba), as a
library without the Windows program: github.com/ssamjung2/mmsstv-portable, commit bf37b7a,
22 September 2026. LGPL v3 or later, see LICENSE. Files unchanged. Left out: its noise
reduction (not used by the receiver), its programs, tests and documents.

tools/sstv_rx.cpp uses the receiver. The transmitter (encoder, vco, vis) only makes test
pictures. Built by build.py with -D_USE_MATH_DEFINES, which Windows needs for M_PI.
