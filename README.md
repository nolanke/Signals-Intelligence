# TMS320C6472: 2 m monitor and benchmark

Bare-metal, single-core DSP benchmark for the TI C6472 EVM (eInfochips board
with onboard XDS100 USB emulator). Not for the C6201/C6701 PCI EVM.

Tests: 16-bit dot product (plain C and SIMD), 64-tap FIR, 1024-point complex
FFT, 32x32 matrix multiply, 32 KB copy, bitwise CRC-32. Each result is compared
with a value computed separately in Python, so a wrong answer shows as FAIL.

## Build

    py -3.9 build.py test    PC check of the results (needs gcc or clang, or CC)
    py -3.9 build.py dsp     DSP image: build/c6472_bench.out (needs TI cl6x)

Set `C6X_CGT` to the compiler folder if it is not found automatically.

## 2 m monitor

    py -3.13 web/server.py   then open http://127.0.0.1:8472

Records FM voice on the 25 kHz channels of the 2 m band and upper sideband on
144.300 MHz (tuned by itself for stations up to 1 kHz off frequency, about 6 s late; from 19:55 to 21:10 the South Dublin Radio Club net on
144.330 instead, see `NET_HOURS` in `tools/radiolog.py`), all at once, leaves out CW identification, and shows each recording
with its waveform. Decodes FT8 on 144.174, MSK144 meteor scatter on 144.360, WSPR on 144.4905 (reported to WSPRnet if you want), CW on 144.050, 3600 baud packet and 1200 baud identification on 144.950, and 1200 baud APRS on
144.800 MHz and from the ISS on 145.825 MHz. SSTV pictures on 144.500 and from the ISS (145.800), SONATE-2 (145.880) and
the Chinese Space Station (145.985) are saved as PNG files, once `py -3.13 build.py sstv` has built the decoder
(MMSSTV's, needs a C++ compiler or Zig, see `CC`). Measures the beacon GB3NGI on 144.482 MHz every 2 minutes and decodes its JT65 message. Notes aircraft that reflect it, by their Doppler shift, and meteors. With an ADS-B receiver on your network it names the flights (`tools/adsb.py`). Also lists every frequency from 143.8875 to 146.2125 MHz where a
signal or carrier was heard, weak carriers on repeater inputs, with a waterfall of the last 24 hours. "Export..." makes a ZIP
of recordings, tables and a report, with check sums. For text of what was said, run
`tools/setup_whisper.ps1` once; the audio never leaves this PC. Pass times of the ISS
and SONATE-2 need your locator in `station.json` and their orbits downloaded from celestrak.org once
a day, see `tools/isspass.py`. The page asks for a password
once `py -3.13 web/server.py --set-password` has set one. Transcripts that mention a term of
your watch list (`watch.json`, see `tools/mentions.py`) are
marked, and emailed with the recording as MP3 once `py -3.13 tools/mentions.py --setup` has your Gmail app
password. To report the FT8
stations heard to pskreporter.info, see `tools/pskreporter.py`; to report the packets of
144.950 to the OARC packet map, see `tools/packetmap.py`; to pass the APRS packets heard on to APRS-IS and aprs.fi, see `tools/aprsis.py`; to report the satellites heard to OscarWatch, see `tools/oscarwatch.py`. Needs an RTL-SDR
dongle, this PC's clock right within a second (for FT8), the board's lower Ethernet port and, to load the DSP, the USB cable.
Recordings go to %LOCALAPPDATA%\C6472-radio and are deleted after 10 days
(`KEEP_DAYS` in `tools/radiolog.py`). Copy any you want to keep somewhere else.

Start it at sign-in (add -Remove to undo):

    powershell -ExecutionPolicy Bypass -File tools\autostart.ps1

To listen on other PCs on the network (they cannot start or stop it; set a
password first), run autostart.ps1 with -Lan, sign out and in, and allow the port once in
PowerShell as administrator:

    New-NetFirewallRule -DisplayName "2 m monitor" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8472 -RemoteAddress LocalSubnet

Away from home: with Tailscale on this PC and on the phone (same account), run this
once; it lasts over restarts. Then open http://<name of this PC>. No router port or
firewall rule is needed. Do not use `funnel` on this port.

    tailscale serve --bg --http=80 http://127.0.0.1:8472

For a guest without Tailscale: a public address, https://<PC>.<tailnet>.ts.net, with a
password of its own (restart the dashboard after setting it). The last line closes it.

    py -3.13 web/server.py --guest-password
    tailscale funnel --bg --https=443 http://127.0.0.1:8473
    tailscale funnel --https=443 off

The board is at 192.168.2.100, so the PC needs a second address. To keep it after
a restart, run once in PowerShell as administrator ("Ethernet" is the adapter):

    netsh interface ipv4 set interface "Ethernet" dhcpstaticipcoexistence=enabled store=persistent
    netsh interface ipv4 add address "Ethernet" 192.168.2.101 255.255.255.0 store=persistent

## Tools

Code Composer Studio with the TI C6000 compiler (cl6x), the EVMC6472 board
definition and `evmc6472.gel`. CCS 21.1 (in D:\ti\ccs2110) contains all of
these, with compiler 8.5.0.

## Another PC

1. Copy this folder, including `recordings/` (the APRS test uses the IQ
   recording there). `build/` is not needed; it is rebuilt.
2. Install Python 3 (3.9 was used) and CCS 21.1 with C6000 support. Plugging
   in the board installs the XDS100 driver; check that Device Manager shows it.
3. PC C compiler for the `*-test` commands, if there is no gcc or clang:

       py -3.9 -m pip install ziglang
       set CC=py -3.9 -m ziglang cc            (cmd)
       $env:CC = "py -3.9 -m ziglang cc"       (PowerShell)

4. If CCS is not in `C:\ti\ccs2110\ccs` or `D:\ti\ccs2110\ccs`, set `CCS_ROOT`
   to its `ccs` folder and `C6X_CGT` to the compiler folder
   (`...\ccs\tools\compiler\ti-cgt-c6000_8.5.0.LTS`).
5. Check: `build.py test`, `aprs-test`, `cw-test` and `net-test`, then with the
   board's program running (`debug/run_net.js`) `net-board`.

## Run

1. In Code Composer Studio, create a target configuration: XDS100 connection,
   board EVMC6472 (or device TMS320C6472). Use Test Connection.
2. Launch it and connect to core 0 (C64XP_A). The board's GEL file runs by
   itself and should print "PLL1 has been configured" (625 MHz).
3. Load `build/c6472_bench.out`, run, and read the CCS console. Results are also
   in `g_bench`; `g_done` is 1 = pass, 2 = failure, 3 = not a C6472.
4. Time START to STOP with a stopwatch to confirm the clock: about 22 s at
   625 MHz.

Cycle counts are measured. Microseconds and rates depend on `CLKIN_MHZ`.
The program does not change the PLL, voltages, flash or external memory.

## Status

Benchmark:

- [x] Results correct on the PC
- [x] Built with cl6x 8.5.0
- [x] Run on the board, 2026-12-24: all pass
- [ ] CPU clock of 625 MHz confirmed (timed from the PC: 600 to 605 MHz)

2 m monitor, seen to work with real signals off the air:

- [x] FM voice recorded, and CW identification left out
- [x] FT8, and reports to PSK Reporter
- [x] APRS on 144.800 MHz
- [x] 3600 baud packet and 1200 baud identification on 144.950 MHz, and reports to the OARC packet map
- [x] Beacon GB3NGI
- [x] APRS packets passed on to APRS-IS
- [x] CTCSS tones of FM signals

Only with synthetic signals so far:

- [ ] MSK144 (recordings of others: yes)
- [ ] WSPR (a recording of others on the PC: yes)
- [ ] Digital voice recognised: DMR, C4FM, D-STAR (synthetic: yes)
- [ ] DTMF digits, the 1750 Hz tone and DCS codes (synthetic: yes)
- [ ] Stations told apart by the fingerprint of their transmitter
- [ ] SSTV pictures
- [x] Packets from a satellite, SONATE-2, on 145.825 MHz
- [ ] Packets from the ISS
- [ ] CW on 144.050 MHz
- [ ] SSB contacts on 144.300 MHz and the net on 144.330 MHz

Not tried yet:

- [ ] Watch list email received
- [ ] Monitor started by itself after a restart of the PC

Addresses are from TI SPRS612G (TMS320C6472 data manual).

## Licence

Copyright (C) 2026 Keith Nolan. This program is free software under the GNU General
Public License, version 3: see `LICENSE`. It comes without any warranty.

The MSK144 decoder (`src/mk144.c`) follows WSJT-X (GPL v3), Copyright (C) 2001-2024 by Joe Taylor, K1JT, Steve
Franke, K9AN, and others, and `tests/msk144` is cut from its samples. So does the WSPR decoder (`src/wspr.c`,
`tools/wspr.py`), Copyright (C) 2001-2018 by Joe Taylor, K1JT, and Steven Franke, K9AN; its sequential decoder is after
Phil Karn, KA9Q (`fano.c`, 1994), and the hash of callsigns by Bob Jenkins.
The sync patterns of digital voice (`src/digital.c`) are from MMDVMHost (GPL v2 or later) by Jonathan Naylor, G4KLX.

Two libraries in `third_party` keep their own licences, in their folders: `ft8_lib`
(MIT; the two FT8 recordings in `tests/ft8` are from it too) and `mmsstv` (LGPL v3 or later).
