# CLAUDE.md - 2 m radio monitor on the TMS320C6472 EVM

Main application: records FM voice on the 25 kHz channels of the 2 m band and
upper sideband (USB) voice on 144.300 MHz (144.330 during a nightly net), and decodes FT8 (144.174), CW (144.050)
APRS (144.800, and the ISS on 145.825), 3600 baud packet (144.950) and SSTV pictures (144.500 and satellites), all at once.
RTL-SDR dongle -> this PC -> Ethernet -> DSP (filters, FM squelch, FM
and SSB demodulators) -> this PC
(drops CW identification, WAV files, web dashboard). 2 m only, by the user's
choice. The board is a TI TMDXEVM6472 (six-core C64x+ DSP, made by eInfochips),
programmed in bare-metal C. The benchmark, APRS and CW programs came first; they
are off the web page but their sources and tests stay, as the monitor uses them.

**Not the C6201/C6701 PCI EVM.** `../TMSC6201` and SPRU269F describe that older
board. Do not take addresses, switch settings, linker files or tools from them.

## Commands

- `py -3.9 build.py test` - check the results on the PC. Run after every change.
- `py -3.9 build.py dsp` - DSP image, `build/c6472_bench.out`
- `py -3.9 build.py tables` - regenerate `src/tables.h` and `src/aprs_tables.h`
- `py -3.9 build.py aprs-test` - APRS receiver on the PC; must find every frame
  in `tests/aprs_expected.txt`
- `py -3.9 build.py aprs-dsp` - `build/c6472_aprs.out` and `build/iq.bin`
- `py -3.9 build.py cw-test` - synthetic Morse in noise, decoded on the PC; each
  case must stay within its error limit. Writes `build/cw_pc.txt`
- `py -3.9 build.py cw-dsp` - `build/c6472_cw.out` and `build/cw.bin`
- `py -3.9 tests/cw_sweep.py` - every CW case with 10 noise seeds: exact runs
  and character error rate. Run it after any change to `src/cw.c`
- `py -3.13 web/server.py [--gain 36] [--no-start] [--lan]` - the dashboard at
  http://127.0.0.1:8472. `--lan`: other PCs can look and listen, not start or stop
  (on at sign-in, by the user's choice). Records at once; builds and loads the DSP
  program over USB if the board does not answer; retries problems every 30 s
- `py -3.13 tools/radiolog.py [--gain 36] [--seconds N]` - same without the page
- `tools/setup_whisper.ps1` - installs speech to text in `%LOCALAPPDATA%\C6472-whisper`
- `tools/autostart.ps1 [-Remove] [-Lan]` - start the dashboard, hidden, at sign-in
- `py -3.9 build.py net-test` - Ethernet service on the PC: ARP, ping, UDP, bad
  and lost packets, the APRS recording, synthetic RTL-SDR signals for APRS and
  for the monitor (Windows' own voice in FM and SSB, CW identification, plain
  carrier, a signal between two channels, a mirror image, a carrier in the
  lower sideband), SSB tuning at five known offsets, 3600 baud packets made by
  `tests/il2p_model.py`, reports for the packet map (none is sent), the waterfall, the export, deleting old recordings and those without words, a lost byte in the dongle's stream,
  FT8 recordings against WSJT-X's own list, PSK Reporter packets (none is sent),
  the beacon GB3NGI in noise, its JT65 message, meteors that reflect it, SSTV pictures (Doppler, a fade, no header, voice and noise), the held squelch, CW of known text, strength and speed, three synthetic WSPR stations and what WSPR messages say, reports for WSPRnet (none is sent), when 2 m counts as open, DMR, C4FM and D-STAR told apart, ISS passes, the watch list and callsigns, flights by ADS-B, and
  the passwords (a server of its own on ports 8479 and 8480). Takes 2 to 4 minutes
- `py -3.13 build.py sstv` - `build/sstv_rx.exe`, the picture decoder for this PC. Needs a C++ compiler (made from
  `CC`; Zig's works). Without it, or after `clean`, sound is recorded but no pictures; net-test builds it too
- `py -3.9 build.py net-dsp` - `build/c6472_net.out` (cores 0, 1), `c6472_ft8.out`
  (core 2), `c6472_cwrx.out` (core 3), `c6472_ssb.out` (core 4) and `c6472_qpsk.out` (core 5); start them on the board with
  `debug/run_net.js` (launcher line below), which leaves them running
- `py -3.9 build.py net-board` - same recording and signal through the board over
  Ethernet, plus the DSP load. Stop the dashboard first. Needs the program
  running and this PC at 192.168.2.101
- `py -3.9 tools/dsplink.py live --mhz 144.8 --gain 20` - live APRS from an
  RTL-SDR dongle, decoded on the DSP. Also `hello` and `replay`
- `debug/ethprobe.js` - prints the Ethernet pins, power, EMAC0 and PHY registers
- `py -3.9 build.py clean`
- Run on the board (core 0, about 30 s; resets the DSP through the GEL file):
  `D:/ti/ccs2110/ccs/ccs_base/cloudagent/node.exe D:/ti/ccs2110/ccs/scripting/launcher.mjs <full path>/debug/run.js`
  `debug/probe.js` only connects and reads the device ID. `debug/run_aprs.js`
  runs the receiver; loading `iq.bin` into DDR2 takes 80 s over the XDS100.
  `debug/run_cw.js` runs the CW decoder (33 s load) and checks that the DSP
  printed the same texts as `build/cw_pc.txt`.

Use `py -3.9`; plain `python` is the Microsoft Store stub on this PC.
`test` needs gcc or clang, or `CC` set. This PC has no native C compiler
installed; the PC tests were run with Zig's C compiler from pip
(`py -3.9 -m pip install ziglang`, then `CC=py -3.9 -m ziglang cc`). `dsp` needs TI `cl6x`, found automatically or through `C6X_CGT`. If a
compiler is missing, say so; do not report that build as passing.

## Layout

- `src/main.c` - benchmark table, timing, report. Results are in `g_bench`;
  `g_done` is 1 = pass, 2 = wrong result, 3 = not a C6472
- `src/kernels.c` - portable DSP code, no hardware access
- `src/platform_c6472.c` - clocks, caches, device ID
- `src/tables.h` - generated by `build.py`; do not edit by hand
- `tests/platform_host.c` - PC stand-in. Its timings are fake
- `link/c6472.cmd` - memory layout; everything is in the core's own L2
- `src/aprs.c` - receiver stages: low-pass/decimate by 3, FM discriminator,
  tone correlators, clock recovery + NRZI + HDLC + CRC. `src/aprs_main.c` runs
  them on the IQ image at DDR2 0xE0000000 (`iq_image()` in the platform files)
- `src/emac_c6472.c` - EMAC0 driver, polled. With `platform_c6472.c`, the only
  files that touch hardware registers
- `src/net.c` - ARP, ping, UDP; `src/netapp.c` - the UDP service (protocol in
  `src/netapp.h`); `src/ddc.c` - RTL-SDR bytes at 1.25 MS/s to 39 kS/s I/Q;
  `src/net_main.c` - main loop, no printf
- `src/monitor.c` - the monitor on the DSP: 2.4 MS/s into 192 channels of 12.5 kHz
  (3072-tap polyphase filter, 192-point FFT with C64x+ intrinsics), squelch, FM,
  12.5 kS/s audio. Runs on core 0. The intrinsics and the plain C must give the
  same audio hash on PC and board
- `src/keyup.c` - how a transmitter comes on; `src/weak.c` - narrow spectra of the repeater inputs; core 0, called by `monitor.c`
- `src/ft8.c`, `src/ft8fine.c`, `src/ft8_main.c` - core 2; `src/cwrx.c`, `src/tone.c`, `src/digital.c`, `src/calls.c`, `src/mkrx.c`, `src/mk144.c`, `src/cwrx_main.c` - core 3;
  `src/ssb.c`, `src/ssb_main.c` - core 4; `src/qpsk.c`, `src/wspr.c`, `src/wsprx.c`, `src/qpsk_main.c` - core 5.
  `src/share.c` - records between cores; `src/rxlink.[ch]` - what passes between core 0
  and these four, at fixed addresses (`link/c6472.cmd`, `link/c6472_rx.cmd`, core 3: `link/c6472_core3.cmd`, core 5: `link/c6472_core5.cmd`). `src/ftcalls.h` - callsigns behind the hashes of FT8 and MSK144
- `tests/il2p_model.py` - IL2P written from its specification, not from `qpsk.c`; gives the
  specification's three examples exactly
- `tools/aprsis.py` - passes APRS packets heard on to APRS-IS (aprs.fi)
- `tools/wspr.py` - what the 50 bits of a WSPR message say; `tools/wsprnet.py` - reports the stations to WSPRnet
- `tools/opening.py` - is 2 m open?
- `tools/oscarwatch.py` - reports satellites heard to OscarWatch
- `tools/packetmap.py` - reads AX.25 and NET/ROM frames, and reports them to the OARC map
- `tools/beacon.py` - is the beacon GB3NGI heard, and how strong
- `tools/jt65.py` - its JT65 message
- `tools/meteor.py` - meteors that reflect it
- `tools/weak.py` - weak carriers on the repeater inputs
- `tools/aircraft.py` - aircraft that reflect GB3NGI; `tools/adsb.py` - which flight it was
- `tools/isspass.py` - pass times of the ISS and SONATE-2; `tools/mentions.py` - watch list and email
- `third_party/ft8_lib` - FT8 synchronisation, error correction and messages, MIT
  licence, C99. Its README.txt names the two changes. `ft8.c` and `ft8fine.c` use its headers and are
  C99 too; everything else stays C89
- `third_party/mmsstv` - MMSSTV's SSTV receiver and transmitter as a library, LGPL v3, unchanged. `tools/sstv_rx.cpp` -
  the program around it (C++11); `tools/sstv.py` - starts it, writes PNG files
- `tests/msk144/pings.wav` - 4 s cut from WSJT-X's two MSK144 samples (GPL v3)
- `tests/ft8/` - two off-air FT8 recordings from ft8_lib and WSJT-X's decodes of them
- `tools/radiolog.py` - `CHANNELS` list, dongle, CW removal (`frames`, `split`),
  WAV files and `log.jsonl`
- `tools/dsplink.py` - UDP client; `tests/net_test.py`, `tests/net_host.c` - tests
- `src/cw.c` - CW decoder: FFT tone search (uses `fft_q15`), quadrature tone
  detector (12 ms), adaptive key thresholds, speed learnt from the first 8
  strong marks, then the first seconds are decoded again with what was learnt
- `build.py` `CW_CASES` - the test signals and each one's error limit
- `web/index.html` - the dashboard: one file, no outside libraries. Title, by the
  user's choice: "Signals Intelligence - 2m band", without "band" on a phone (`.wide`), to stay on one line. The channel cards
  show only what was heard in the 6, 12 or 24 hours chosen under the waterfall (`channels()`; a button shows the rest), by the
  user's choice; all are still recorded. The waterfall shows 6, 12 or 24 hours; its heading, colour key and
  selector are under it, by the user's choice, so that it joins the band chart. A click
  on a channel card plays its newest recording. DSP load is at the very end of the page, in the centre, by the user's choice, a bar for each
  core (`cores()`: name a core's job there), over the last minute (`Load`: the DSP's 32-bit counts begin again at 0 after 7037 s of work, 3 hours for core 0),
  and one for this PC's processor. Not its temperature: Windows' "Thermal Zone" counter stays
  at 27.9 C under any load here. Recordings
  are one closed list too, in it grouped by channel, newest on top, each closed until clicked, like the FT8, CW, packet, APRS and
  frequency lists (`fold()`), by the user's choice
- `web/server.py` - its server; `web/login.py` - passwords and cookies

## Who can reach the page

All by the user's choice, 2026-12-24. Everybody but this PC can look and listen, not
start or stop; the home network can also correct texts.

| From | Address | Password | Needs |
|---|---|---|---|
| This PC | http://127.0.0.1:8472 | own (`login.json`) | - |
| Home network | http://(LAN address):8472 | own | `--lan`, firewall rule "2m-monitor": TCP 8472, LocalSubnet |
| The user's Tailscale devices | http://(PC name) | own | `tailscale serve` to 8472 |
| A guest, no account | https://(PC).(tailnet).ts.net | guest (`guest.json`) | `tailscale funnel` to 8473 |

- Never a router port, and never `funnel` to 8472: that is plain HTTP with the short
  password. 8473 (class `Guest`) listens on 127.0.0.1, only if there is a guest password.
  It takes only that one, leaves out the folder, error texts and email state, and
  serves 40 connections at most.
- `serve` and `funnel` connect from 127.0.0.1, so `peer()` reads X-Forwarded-For. Use
  `peer()`, not `client_address`, to decide who is local.
- `login.json` and `guest.json` in the recordings folder hold salted hashes. Change them
  with `--set-password` or `--guest-password`, then restart the dashboard. 5 wrong tries
  from one address, or 30 in all, close the login for a minute. Cookies last 30 days.
- Keep passwords, tailnet name and addresses out of the project. New data for the page:
  ask whether a guest may see it.
- The page asks every second: unchanged answers are 304 (ETag), others gzip. About 2 kB/s
  for each viewer instead of 340.
- It asks ten things at once, so `Server` lets 64 connections wait. With Python's default of 5, Windows refused some, Tailscale
  answered 502, and the page went on and off for guests (2026-12-25). It now says "Cannot reach" only after three misses in a row.

## Web API (web/server.py)

With a password set, all of it needs the cookie that `POST /login` gives; else 401.
No `login.json`: no password.

- `GET /api/status` - state off/starting/on/stopping, error, levels, counts, `pc` (load, %),
  `hits` (recordings of the last 24 hours with a term of the watch list)
- `GET /api/log?channel=&day=YYYY-MM-DD&mention=1` - `groups`: the channels with their counts; `entries`:
  the newest 50 of each channel, or 300 of the one asked for; `wave` = outline;
  `mention`: only those with a term of the watch list
- `GET /api/activity` - every active frequency, first and last heard, time on air;
  `levels`: dB of every step now, for the band chart
- `GET /api/packets` - APRS packets: newest 100 from satellites, newest 20 of each station on 144.800, and `stations` with their counts
  (one that beacons all day had pushed the first satellite packets off the list, 2026-12-25); `/api/ft8`, `/api/cw` - newest 200;
  `furthest`: the most distant FT8 station of the 10 days, km between locator squares
- `GET /api/wspr` - newest 200, `furthest`, `report`: state of the reports to WSPRnet; `GET /api/digital` - digital voice, DTMF, 1750 Hz and DCS heard, newest 200; guests do not get the digits
- `GET /api/opening` - `now`: why 2 m counts as open at the moment; `entries`: the last 20 openings
- `GET /api/qpsk` - newest 200 packets of 144.950; `report`: state of the packet map reports
- `GET /api/waterfall` - which step was active in each 10 minutes of the last 24 hours, how
  strong (dB) and how long (s); `measured` 0: only the recordings are known (`water.json`)
- `GET /api/export?from=&to=&channel=&note=[&count=1]` - ZIP for evidence or reports
  (`tools/export.py`): report, WAV files, tables, SHA-256 sums. Not for guests
- `GET /api/beacon` - GB3NGI every 2 minutes of the last 24 hours, newest first: heard, dB in 500 Hz, Hz off; `jt65`: its message, null: not decoded; `meteors`: how many, null: not looked for. Guests see both, by the user's choice (2026-12-26)
- `GET /api/meteors` - newest 200, `day`: how many in 24 hours, `minutes` of plain carrier in them, `hour`: meteors an hour, null under 60 minutes. Guests see it, by the user's choice (2026-12-26)
- `GET /api/pictures` - newest 100 SSTV pictures; `GET /api/picture?id=&n=` - one as PNG
- `GET /api/iss` - ISS passes of 10 degrees or more in the next 24 hours; `sonate`: those of SONATE-2
- `GET /api/audio?id=` - the WAV file, with byte ranges
- `POST /api/start?gain=`, `POST /api/stop`. Other sites' POSTs are refused

## How the monitor decides

- Channels, by the user's choice (2026-12-24): 25 kHz spacing, S8-S23
  (145.200-145.575, S20 = 145.500), 144.525, the outputs of
  RV48, RV49, RV50, RV52, RV54, RV56, RV58, RV59, RV60, RV61 and RV62 (145.600-145.775; RV56 and
  RV62 are linked and carry the same audio; names from the list of irts.ie, 28/11/2026), V17 (145.2125, EI2MOG Dundalk
  Amateur Radio Society), V23 (145.2875, EI2AIR Dunshaughlin, EchoLink), ISS-V (145.800, voice and SSTV pictures of
  the space station), SONATE (145.880, pictures of SONATE-2), CSS (145.985, the Chinese Space Station), SSTV (144.500, calling frequency for
  pictures) and USB on 144.300. RV50, RV58, RV59, V23, S23, SSTV and the satellites: since 2026-12-25. Dongle centre 145.050 MHz, 2.4 MS/s.
- Dongle gain 36 dB, since 2026-12-25; 25 before. At 25 its own noise hid weak signals: from 25 to 36 the
  noise rises by 7 dB, a signal by 11 (EI4FNB: 14 dB over the noise, then 18). Above 36 little more is won.
  Levels are therefore 11 dB higher than in older recordings. The strongest repeater comes in at -17 dB, nothing clipped.
- The filter bank still has 12.5 kHz steps and 17 kHz wide filters. All 192
  steps are measured: if the signal is stronger on the next step, the channel
  stays shut, so of RV48/RV49/RV50, RV58/RV59/RV60/RV61/RV62 or S11/V23/S12 only the stronger is recorded. Signals on other 12.5 kHz channels are therefore not recorded.
- The dongle's stream sometimes loses an odd number of bytes. I and Q are then
  swapped until the next slip and signals appear mirrored about the centre (V17 on
  144.8875, RV62 on 144.525: seen 2026-12-24). `twin_block()` in `monitor.c` counts the
  blocks in which a signal has a mirrored twin of the size a lost byte gives; `Slip` in
  `radiolog.py` then drops one byte, within about 0.5 s of a signal. Blocks with a step
  above -21 dB do not count: 144.950 (local, -7 dB) overloads the dongle, which mirrors it
  in a good stream too. Until then two rules help: a channel stays shut if its mirror
  frequency is 3 dB stronger; and if two channels on the list mirror each other (S12 and APRS, S23 and S-EMG, ISS-V and
  SSB, SSTV and RV48), neither FM channel opens while they carry one signal (`m_image`). Before that APRS opened S12, 2026-12-25. No other
  centre is free of such pairs. Images of strong signals still show in the list of active frequencies: 144.325 is RV62.
- FM squelch: envelope steadiness, mean(p^2)/mean(p)^2, 1 for FM and 2 for noise,
  so it does not depend on the level. 5 or more opening in the same 25.6 ms are
  refused (overload).
- USB: 300-2700 Hz, tuned by itself for stations up to 1 kHz off, on core 4 (`ssb.c`; the
  method is described there). It keeps 6.1 s of the 144.300 step and looks ahead, so the
  audio is 6.2 s late (`SSB_LATE`), already tuned from the first word. With real FM voices
  turned into SSB (24 of 9 s, 2026-12-24): right within 30 Hz for over 90% of the time in 21 at
  12 dB, 18 at 6 dB, 13 at 2 dB; mostly within 10 Hz. "Sure" (`tuned_sure`, no "?" on the page)
  was right in every 2.2 s and 4 s call tried, but is no guarantee: real contacts are untested. If it finds nothing it keeps the last
  tuning, or 0 after a minute. Two steady tones or FM on 144.300 can move it; noise, a
  carrier and CW do not. Noise that repeats is a pitch to it: tests need noise that does not.
- SSB net of the South Dublin Radio Club on 144.330, nightly 20:00 to 21:00, by the user's choice (2026-12-25): from 19:55 to 21:10 local time (`NET`, `NET_HOURS`,
  `net_on()` in `radiolog.py`) the SSB channel is 144.330 in place of 144.300, as core 4 can tune one. It is 5 kHz above the step of
  144.325 (`MON_USB_UP`); core 4 turns it down by a fifth of a turn a sample. `Monitor.run()` returns at the change and the server calls it
  again: a few seconds are lost, and the counts since the start begin anew. It waits for a picture to end. Recordings of the net stay even
  without words. 144.325 mirrors RV62: that must not shut RV62 (`is_leak()`), but its image can disturb the net. Both channels at once
  would need a second tuner on core 5 with its 6 s in the shared RAM, and more of core 0's audio ring.
- SSTV pictures, by the user's choice (2026-12-25), on SSTV, ISS-V, SONATE and CSS (`PICTURES` in `radiolog.py`). The DSP
  holds their squelch open until 30 s without a signal (`MON_PICTURE`, `HOLD`), and `Log` fills lost blocks with silence, as
  a gap would shift the picture. At the end of the transmission `sstv_rx` looks for pictures: all of MMSSTV's modes but
  AVT 90 and the narrow ones (36: Robot, Scottie, Martin, PD, P, MR, MP, ML, SC2, B/W). The library alone also starts on
  noise or voice, so the 1200 Hz line sync must be there too: no false picture in 336 real recordings, 2026-12-25. A
  picture whose header was missed is found by its line sync. Doppler, an offset after the FM
  detector, is taken out: 5 kHz either way was tried through the whole chain (3.4 kHz is the most the ISS gives).
- SONATE-2 is halfway between two steps, so with Doppler it would leave either. `MON_BETWEEN` adds both steps in phase and
  levels the sum (`between()`): mean error of a test picture 7 of 255, 26 when it only took the stronger step.
- Satellites with SSTV on 2 m, checked 2026-12-25 (status.amsat.org, amsat.org "Image satellites", db.satnogs.org): ISS and
  SONATE-2 only, both by schedule. CSS is in the SatNOGS list, but AMSAT does not have it. The others are on 70 cm.
- Beacon GB3NGI, 144.482 MHz (Slieve Anorra, IO65VB), by the user's choice (2026-12-25): a measure of conditions. It
  comes in 6 to 9 dB under the noise in 500 Hz, so not for core 3: core 0 sends 800 Hz around it to the PC
  (`MON_BEACON`, `beacon()`), and `tools/beacon.py` looks for its carrier in each 2 minutes of UTC. It must be there
  when the beacon's timetable has a carrier, not during JT65b, and JT65b's strongest tone only then. Found down to
  -22 dB (40 of 40; none in 2000 cycles of noise); steady carriers and other timetables are not taken for it. It is GPS-locked, so `hz` shows how far
  off the dongle is: -48 to -40 Hz on 2026-12-25, changing with temperature. `BeaconLog.offset()`, the middle of the last hour, is taken off
  the frequencies of FT8 (also for PSK Reporter), CW and SSB, by the user's choice. FM needs none. `beacon.jsonl`, 10 days. GB3WGI (144.487, same step) was not heard that day.
- JT65B of GB3NGI, by the user's choice (2026-12-26): `tools/jt65.py`, on the PC, from the same slice, once a cycle in which the beacon is heard. Written from K1JT's description
  (QEX 2005), not from WSJT-X. Reed-Solomon (63, 12) with erasures; a message counts only when 26 of the 63 symbols are as received. All 20 cycles recorded that day gave
  "GB3NGI IO65VB", -11 to -18 dB in 2500 Hz. Only at the beacon's frequency: not a decoder for stations. Kept in `beacon.jsonl` as `jt65`: text, snr, dt, hz, same.
- A recording with pictures keeps its sound uncut and gets no transcript. PNG files lie beside the WAV
  (`<id>_1.png`), go with it after 10 days, and are in the export. Guests see them too.
- The DSP sends all of the USB audio; `SsbGate` in `radiolog.py` opens when
  the upper sideband is 3 dB above its usual noise and above the lower sideband,
  and closes 1.5 s after the last syllable.
- An FM transmission ends 0.5 s after the signal. It is kept if it has 0.4 s of sound
  that is neither a single tone (CW) nor hiss; CW parts are cut out.
  EI2SBR (RV62) sends 600 Hz with a strong third harmonic, so `keyed()` looks for
  one steady pitch with its harmonics. EI2CYR (RV49) has hiss over its 1000 Hz (60 to 80% of the sound is tone),
  so `keyed()` also tests the de-emphasised sound, where it is about 90%. Digital modes
  are not recognised and are saved as noise.
- Active frequencies: the DSP counts, for each step from 143.8875 to 146.2125 MHz, the
  blocks with a steady envelope (`band_block()`, message 8); the PC also counts a
  level 8 dB over the usual noise (`Activity`). Kept in `activity.json`, 10 days.
  Step 0 (145.050, also the RV52 input) has the dongle's own DC and is left out of this list.
- APRS, 144.800 MHz: core 0 passes that step of the filter bank to core 1, which runs
  three 1200 baud receivers with different tone balance (`src/packet.c`). Tone window 13 samples, and a 5.5 kHz
  filter before the FM detector: with 10 samples and no filter, real packets 10 dB over the noise had wrong bits. Cores only
  write into each other's L2 (0x1n800000, SPRS612G memory map; snooped, SPRU871K
  4.3.8), and every record has a check sum. Packets go to `packets.jsonl`, 10 days.
- ISS, 145.825 MHz: the same receivers again, on core 1, but without that filter. Doppler (3.4 kHz at most) is a
  steady offset after the FM discriminator; `pk_poll()` takes the mean away. Without
  that nothing decodes at the largest shift.
- Passes of the ISS and SONATE-2: `tools/isspass.py`, own SGP4, checked against the sgp4 and skyfield
  libraries (not needed to run). Orbits from celestrak.org every day (6 hours after
  a failure), by the user's choice; kept in `iss.json` and `sonate.json`. SONATE-2 is at about 330 km and sinking (2026-12-25): when it is gone, take it out. The locator comes from `station.json` and is never sent.
- FT8, 144.174 MHz USB, audio 200-3000 Hz: core 2. The PC tells the DSP where the UTC
  2 minutes start, for the 15 s periods and WSPR (`SlotClock`: the smallest delay of the samples), so this PC's clock
  must be right within about 1 s. The library finds candidates; `ft8fine.c` decodes them with the
  phase of the tones, 1 to 3 symbols together, integers only; each message is then taken out of the
  samples and the rest is looked at again, 3 times in all. 16 (at times 15) of 18 and 18 of 20 messages of WSJT-X, none
  that it does not have (R2ATW, under a signal 14 dB stronger, comes in 5 of 7 starting points), none from noise. Synthetic: 18 of 18 at -19 dB, about half at -20.5 dB; the
  library alone 7 at -19 dB. Strengths read up to 11 dB above WSJT-X's on a full
  band and are right within 1 dB for test signals. `ft8.jsonl`, 10 days.
- PSK Reporter: `tools/pskreporter.py` sends the FT8 stations heard, by the user's choice
  (2026-12-24). On only with `station.json` (callsign, locator, `"pskreporter": true`) in
  the recordings folder; keep these out of the project. A packet at most every 5 minutes,
  a callsign once an hour, none known only by its hash. RR73 looks like a locator but
  ends a contact. Never report injected or replayed signals: tests must not use that
  folder's `station.json`. Test listener: pskreporter.info port 14739
- CW, 144.050 MHz +-2 kHz: core 3 finds keyed carriers (0 dB in 500 Hz) and decodes up to
  four at once with `cw.c`, starting back at the first dot. Clean from about 8 dB, 18-33
  WPM with 10% timing error. A transmission ends after 2.5 s of silence. A key down for
  2 s is a carrier and is left alone. `is_morse()` in `radiolog.py` drops what noise and
  voice make: mostly E, I, T and unknown characters. `cw.jsonl`, 10 days.
- 3600 baud packet, 144.950 MHz: core 5 (`qpsk.c`). NinoTNC mode "3600 QPSK IL2Pc": FM, a 1650 Hz
  tone, 1800 symbols/s, IL2P with CRC (specification draft v0.6, tarpn.net). Three receivers with
  different treble, as transmitters may or may not raise it. Their filters are made for noise that rises
  with frequency, as after any FM detector (`qpsk_tables_text()`), and a 5 kHz filter goes before the
  detector. Error correction first takes the bytes as they are, then with the least sure ones as unknown
  (`read_header()`, `read_block()`). Together, 2026-12-25: a real packet that had been missed came through in
  29 of 30 tries with a little more noise, before in 4. Judge changes with real bursts, not only with synthetic ones.
  Without a right CRC a packet counts only if nothing had to be repaired, and is not reported. `qpsk.jsonl`, 10 days. A receiver
  that has it without a right CRC waits 2 blocks for the others, else a good copy is lost. The stations also
  identify in 1200 baud AFSK: core 1 decodes that as a third channel. These are in the same list, not reported to the map.
- MSK144, 144.360 MHz, by the user's choice (2026-12-26): `src/mk144.c` on core 3, the method, LDPC code and sync word of WSJT-X (GPL v3)
  in whole numbers; `src/mkrx.c` passes blocks in and text (ft8_lib) out. 8 kS/s; every 0.29 s the last 0.58 s: lines in the squared signal
  give place and frequency (up to 200 Hz off), then 1 frame or the sum of 2 or 3. Not done: the short messages (MSK40), and WSJT-X's sums of 4 to 7 frames.
  During a search `mk_breathe()` lets CW and CTCSS run, or their blocks would be lost. PC trial, 28 pings each: 0.08 s at 5 dB 92%, at 3 dB 71%;
  0.15 s at 1 dB 100%, at -1 dB 75%; none false in 5.2 hours of noise. The same text is reported once in 12 s. The list goes to guests, and the stations to
  PSK Reporter in FT8's packets (it allows one in 5 minutes), by the user's choice. Best chance: the Quadrantids, 3 and 4 January.
- Aircraft scatter, by the user's choice (2026-12-26): `tools/aircraft.py`, on the PC, from the slice of GB3NGI. Only the plain carrier is used, 38 s of every 2 minutes. An echo is a line
  beside it whose Doppler shift falls: positive before the aircraft crosses the line from the beacon to here, negative afterwards. The sum along each straight line, -2 to +1 Hz/s, up to 260 Hz off, must be 2.45
  times the noise in the 23 s part, 2.9 in the 14 s part: once in 50000 cycles of simulated noise; 2.0 and 2.35 where an aircraft seen in the last 4.5 minutes should be. Left out: rising lines,
  the same line on both sides (hum), lines that are there without the carrier (a whistle), and readings beside a stronger line. Seen that day at 13:55 and 14:07, 13 to 18 dB
  under the carrier, -0.15 to -0.35 Hz/s. `aircraft.jsonl`, 10 days, a line for each time seen, `n` the aircraft. Section "Aircraft scatter" (`GET /api/aircraft`); guests see it, by the user's choice.
- Flights, by the user's choice (2026-12-26): `tools/adsb.py` asks an ADS-B receiver (dump1090 and the like) every 5 s and works out the Doppler shift of GB3NGI by way of each aircraft. The one within
  4 Hz and 0.2 Hz/s together gets its name, unless another fits less than that much worse. At other moments than the right one a flight fits 4% of the time. On only with `"adsb"` (url; lat and lon,
  else those of `"aprsis"`) in `station.json`. The receiver's clock may be wrong, its difference is measured. The position must be right: 4 km off was 10 Hz off. Guests see flight, height and distance, by the user's choice.
- Meteor pings, by the user's choice (2026-12-26): `tools/meteor.py`, on the PC, from the slice of GB3NGI, plain carrier only, 38 s of every 2 minutes. A second carrier 18 to 80 Hz beside it, 12 times
  the noise in 0.24 s, or the beacon itself 6 times stronger than in the 1.5 s before and after; shorter than 1.5 s. Noise alone, simulated: about one in two weeks. Left out: moments when the whole slice is
  1.5 times louder (bursts of 0.3 to 0.7 s, many an hour here), fading, aircraft. None in 18 cycles recorded that day. `meteors.jsonl`, 10 days. Only the beacon's path: not a count of all meteors.
- WSPR, 144.4905 MHz (dial 144.489 USB), by the user's choice (2026-12-26): core 0 sends the step of the beacon GB3NGI, which has it too
  (3 kHz up), to core 5 as a second channel (`RX_WP`). `src/wspr.c`: the method, sync word and metric table of WSJT-X (`wsprd.c`, GPL v3), and a
  sequential decoder after Phil Karn, KA9Q, written anew. 375 S/s, 100 Hz each way, 114 s of each 2 minutes. `src/wsprx.c` passes blocks in and the 50 bits out;
  during a search `wp_breathe()` lets the packet receiver run. `tools/wspr.py` unpacks them, also long callsigns and the hashes that stand for them.
  Not done: WSJT-X's second pass after taking out what was found. PC trial: 7 stations in WSJT-X's sample of 2015-04-26, all of them in WSPRnet's
  database for that minute (it probably had an eighth). Synthetic: 16 of 16 at -28 dB in 2500 Hz, 28 of 32 at -29, 9 of 32 at -30; none false in 2 h 40 min of noise.
  On the board a period of 2 minutes takes 5.5 s of core 5, and the messages come 5 s after its last sample.
  Live, a block must be taken at every pause of the search: with one for every four spectra, 40 were lost (2026-12-26).
  `wspr.jsonl`, 10 days, dongle's error taken off. Guests see the list, and `tools/wsprnet.py` reports the
  stations to WSPRnet, one request each, by the user's choice (2026-12-26). On only with `"wsprnet": true` in `station.json`; what cannot be sent for 6 hours is dropped.
  Regular stations are in Britain (checked in WSPRnet's database, 2026-12-26).
- Digital voice: `src/digital.c` on core 3 says whether an open FM channel carries DMR (from a repeater or not), C4FM (Fusion) or D-STAR, by the user's
  choice (2026-12-26), to see which decoder is worth writing: such a recording is noise and is deleted. It gets the audio that goes to CTCSS and looks for the
  sync patterns (from MMDVMHost, GPL v2 or later); two a whole number of frames apart are needed. Reported as a "tone" of 1 to 4. `digital.jsonl`, 10 days; guests see it.
  PC trial, C/N in 12.5 kHz: DMR and C4FM all found at 5 dB, mostly within 0.4 s, D-STAR at 7 dB within 2.3 s; none false in 176 minutes of our recordings and 59 of noise.
  Neither callsigns nor speech. Speech would need the AMBE+2 codec. Only our FM channels: 144.6125 and 144.825 MHz are not among them.
- Openings: `tools/opening.py` looks every minute, by the user's choice (2026-12-26): FT8 (two messages) or WSPR from 500 to 3500 km in the last hour, or the beacon
  GB3NGI 8 dB stronger than the middle of all its measurements (at least 12 hours of them). A single FT8 message can be a meteor or an aircraft: F6DBI, 639 km, 2026-12-26, was
  probably one. A line on the page, for guests too, and one email for each opening (`Mail.note()`), after 3 quiet hours the next; an email that waits over 3 hours is dropped. `openings.jsonl`.
- Calls: `src/calls.c`, called by `tone.c` on core 3, finds DTMF digits, the 1750 Hz tone and DCS codes, by the user's choice (2026-12-26). They come as
  "tones" too, see `tn_msg_t`; `tools/calls.py` makes them into names and strings. DTMF: every 12.8 ms the last 25.6 ms of the difference of neighbouring
  samples, which weakens a CTCSS tone; 65% of the sound in one low and one high tone, twice in a row. Speech has single ones (38 of our recordings of
  179 minutes), so the PC wants three digits, each 77 ms to 1.5 s after the one before. 1750 Hz: 0.15 s. DCS: 1.024 s folded over the 23 bits, a right Golay word, twice in a row.
  Where the word begins is not known, so aliases get the usual name; the code upside down (`inverted()`) is not told apart, for which way up is right is not confirmed.
  PC trial, C/N in 12.5 kHz: DTMF of 40 ms at 9 dB, most digits at 7; DCS all 105 codes at 7 dB; no CTCSS tone taken for DCS; no DCS and no 1750 Hz in 179 minutes
  of recordings, nothing in 40 of noise. DTMF was in three or four recordings of V17 of 2026-12-25. In `digital.jsonl`, even if the recording goes, and with the recording
  (`dcs`, `dtmf`). Digits can be the commands of a repeater: guests see neither them nor `dcs` and `carrier` until the user says so.
- Fingerprints: `calls.fingerprint()` on the PC keeps in `prints.jsonl`, 10 days, of each FM transmission of half a second or more: carrier off the channel (the dongle's
  error taken off), deviation, the frequency in the first 150 ms every 5 ms, and the CTCSS tone as measured. The user's wish (2026-12-26): tell stations apart. Not done:
  putting them into groups; first see from live data what differs. The saved WAV files cannot be used, a high-pass took the carrier off. Through a repeater it is always the repeater.
- Interference, by the user's choice (2026-12-26): recognise a transmitter that was marked before, by its fingerprint. The inputs of the repeaters in the
  south and of Three Rock, Kippure and Sliabh Bán are channels (`RV48-IN` to `RV62-IN`), for on an output it is always the repeater that is measured. 145.050 is the dongle's centre: `centre()` in `monitor.c` takes its
  offset away, a slow mean. Section "Stations heard directly on repeater inputs" (those heard only on simplex behind a button; `GET /api/transmitters`, not for guests): the user marks one there (`POST /api/interference`, as for texts), in
  the database until the mark is taken away; its recording then outlives the 10 days. `tools/interference.py` compares. A good match: carrier within 150 Hz and
  either the same way of settling, seen only on a bare carrier, or the same CTCSS tone equally far off its standard. "Same carrier only", within 60 Hz, says little: several of our repeaters
  are that close. Measured live, 2026-12-26: RV54 four times within 11 Hz, tone 111.00 to 111.01 (110.9), starts all different under speech; no good match among 123 pairs of different
  repeaters. Another tone or none does not count, for each repeater wants its own. The fingerprint is
  of any FM transmission, before the sound is judged. If two send at once it is of a mixture. Each transmitter gets a number and with it a picture on the page (`icon()`), by the user's choice.
- Stations, by the user's choice (2026-12-26: weeks of history, a count for each station): `stations.db` in the recordings folder, SQLite, class `Stations`. Transmissions heard directly are kept 90 days,
  stations and their counts for good. One line for each station on the page, its transmissions on a click (`GET /api/transmissions?n=`). `POST /api/station` gives it a callsign or deletes it, as for texts. Callsigns
  in the transcripts are counted for each station (`heard()`), but only the user names a station: they can be the other station's, or in a recording that is played.
  "Not sure": only the carrier is alike; if it fits two stations it goes to the one that comes on alike, or to none. Carriers drift, V17's by 170 Hz in an afternoon: compared is the first
  transmission of a station and the last sure one of the last 2 hours (`fits()`). Nothing of this for guests, and the database never into the repo.
- Starts of transmissions, by the user's choice (2026-12-26): `src/keyup.c` on core 0 keeps I and Q, 8 bits with a shift for each block, of every FM channel from the block before its squelch
  opened, 6 blocks, 154 ms: the carrier rises before the squelch opens. `calls.keyup()` makes of them the time from 10 to 90% of the amplitude, and level and frequency every 0.4 ms from 6 ms
  before half of the amplitude to 30 ms after. In the fingerprint (`key`), and I and Q themselves in `stations.db`, table `starts` (as long as the transmission; of repeaters 10 days),
  for a better comparison later. The channel is 12.5 kHz wide: nothing faster than 0.1 ms can be seen. Two are alike (`rises()`) within 0.6 dB and 150 Hz: 38% of the pairs of
  one transmitter, 1% of those of two, 14% of the worst pair (385 starts of 8 transmitters, 7 of them repeaters, limits set on one half and tested on the other). So it only chooses between stations with the same carrier;
  not alike says nothing, for V17's transmitter comes on in 2.8 ms or, one time in four, at once.
- Weak carriers on the inputs of the repeaters, by the user's choice (2026-12-26): `src/weak.c` on core 0 filters each of the 8 (mode `MON_INPUT`) to 5 kS/s and adds up 8 half-overlapping FFTs of 512: a spectrum
  of 9.8 Hz a step every 0.41 s, one byte a step. `tools/weak.py` decides: a line 3.7 times the noise in two spectra together, that is not usual there (mean of 2 to 3 minutes: the dongle's
  own lines). Noise alone, simulated: about one a week. A pure carrier is found down to some -20 dB in 12.5 kHz, the squelch needs +8. Not taken: a line while a step beside or the mirror image is 25 dB stronger.
  Only for bare carriers: speech spreads them. `carriers.jsonl`, 90 days; `output`: the repeater came on too. `GET /api/carriers`, not for guests.
- Spectrum of the quietest pieces of a transmission (`calls.spectrum()`, 24 Hz and up in 33 bands), kept with each fingerprint since 2026-12-26 but not yet used: for a comparison by steady state, k-NN, as in the user's
  own paper of 2008 (cited there). It needs a bare carrier. First try it on transmissions known to be of one station, `quiet` (Hz of deviation) small. A match is no proof; never show it to guests.
  Nothing about a particular case of interference belongs into this file or a commit: the repository is public.
- CTCSS: `src/tone.c` on core 3 finds the low tone under the voice of the FM channels, by the user's choice (2026-12-26); core 0
  sends it the audio of every open one (`tn_send()`). 1250 S/s, the 50 standard tones every 0.5 s over the last 1.024 s; two looks in a
  row must agree, so 1.6 s are needed. At least 100 Hz of deviation, steady, and within 0.5% + 0.3 Hz: 150 Hz of
  mains hum is not taken for 151.4. 100, 180, 200 and 250 Hz of hum would be. It goes with its recording (`"ctcss"` in log.jsonl), to guests too.
  PC trial: all 50 tones at 300 Hz and more under voice, 2 of 450 missed in 3 s; none found in 20 minutes of voice and noise.
  Repeaters here send one: older recordings have 77.0 on RV50, RV56 and RV62, 67.0 on RV52, 110.9 on RV59, 123.0 on RV60, 88.5 on V17.
- OscarWatch: `tools/oscarwatch.py` reports the ISS (packets, SSTV) and SONATE-2 (the same) to oscarwatch.org, by the user's choice (2026-12-26). Off
  without a token (`--setup`; encrypted in `oscarwatch.json` in the recordings folder). Only what was heard, never "off": a relayed packet
  is "on", a beacon "telemetry only", a picture with sync "on"; only with the satellite above the horizon, one a pass and mode. Each waits for
  the user's click on the page, unless `--auto on`, which the user chose (2026-12-26). Callsign and locator are the account's. They have no SSTV entry for the Chinese Space
  Station. Guests do not see the section. OscarWatch passes reports on to AMSAT, a setting of the account.
- APRS-IS: `tools/aprsis.py` passes the packets of 144.800 and 145.825 on to euro.aprs2.net, and so to
  aprs.fi, by the user's choice (2026-12-26). On only with `"aprsis"` (callsign, passcode, lat, lon) in `station.json`;
  never put these in the repository. Receive only (`qAO`); not passed on: TCPIP, TCPXX, NOGATE, RFONLY, queries, third-party
  packets, 144.950. A packet older than 30 s is dropped, not sent late. An own mark every 30 minutes.
  Replayed or injected packets must never get there: tests use a server of their own.
- Packet map: `tools/packetmap.py` sends each of these packets to the OARC network map
  (node-api.packet.oarc.uk), by the user's choice (2026-12-25). On only with `"packetmap": true` in
  `station.json`. It sends the callsign, stations, kind, numbers and lengths; never the text or the locator.
  The user's own packets are left out. As for PSK Reporter: never report injected or replayed signals.
- Text: `Transcriber` in `radiolog.py` runs `tools/transcribe.py` (Whisper small.en,
  on this PC, one thread, idle priority, resting as long as it works) on each recording, newest first, and
  keeps it as `.json` beside the WAV. Its own speech detector is off: it rejected
  real FM voice. Recordings under 6 s get a hint (`HINT`) with made-up callsigns: tried on
  real ones 2026-12-24, short calls came out right, but longer ones lost sentences, and
  noise stayed empty. Callsigns are often wrong. Without the install there is no text.
- On the inputs of repeaters (`INPUTS`) all sound of half a second or more is kept for 10 days, words or not, by the user's choice (2026-12-26): to know a station by ear, "Listen" in the list of stations. Guests neither see nor hear the inputs, until the user says so.
- Recordings without words, by the user's choice (2026-12-25): when Whisper finds none, the recording is deleted (`_wordless()`),
  so it shows as "Transcribing" until then. The same if it only has a phrase Whisper invents for noise (`INVENTED`: "Thank you very much") and
  is mostly noise (`hiss()` in `transcribe.py`). Noise alone is no reason: EI3LI, a real call, is as noisy. If transcribing fails, or Whisper is not
  installed, it stays. A recording whose text the user clears is deleted too, with its training copy (`edit()`). The net's recordings stay. SSTV must be preserved, says the user: never on the channels with pictures; and there sound like SSTV in which no
  picture was found is kept whole (`like_sstv()`), as `clean()` cut parts out of it as CW.
- Texts can be corrected on this PC and, with the own password, from the home network (Edit; `POST /api/text`,
  `may_edit()`), not over Tailscale or by guests: the user's choice, 2026-12-25. The first text stays in the `.json`
  under `first`. Nothing is emailed.
- Training (`tools/training.py`), by the user's choice (2026-12-25): each corrected recording is copied with both texts to
  `training` in the recordings folder. These copies are not deleted after 10 days, only by the user; keep them out of the project. A
  phrase put right in the same way in two recordings is put right in new texts (`learn()`; first seen live 2026-12-25 13:43). From 30 corrections, run it in
  the Whisper Python: it measures, on corrected recordings, whether telling Whisper the missed names helps, and only then does so.
  2026-12-25, 32 recordings, 547 words: 161 wrong without the names, 205 with them. Not used; the 161 is what another model has to beat.
- Watch list: `tools/mentions.py` finds its terms (`watch.json` in the recordings folder,
  read at the start; IRTS if there is none) in new transcripts, callsigns also spelled out.
  The page marks them. The text, with the recording as MP3 (`tools/mp3.py`, in the Whisper
  Python), is emailed to the user, by their choice (2026-12-24), through Gmail with an app
  password that the user types in (`--setup`); until then it waits in `outbox.json`.
  Address and password (DPAPI) are in `mail.json` in the recordings folder: keep both out
  of the project, and off the page.
- Callsigns said, written or spelled, are shown at each recording (`callsigns()` in
  `mentions.py`). Only complete ones. A few sound-alikes seen in real transcripts
  (`ALIKE`, `NAMES`) count inside a spelled callsign; the page draws those tags dashed.
  Other misheard words are not guessed, except the channel's own repeater, one letter off
  (`repeater()`), and on the RV channels India 2 is EI2 (V17: "I2M-OT" was EI2MOG, says the user).
- Recordings: `%LOCALAPPDATA%\C6472-radio` (or `RADIO_LOG`), kept out of OneDrive
  on purpose. Deleted after 10 days with their log lines, by the user's choice
  (`KEEP_DAYS`, checked hourly while the dashboard runs); 1.5 MB per minute.
- Start after a reboot: the DSP boots the factory demo from NAND; the dashboard
  then loads the monitor over USB. NAND has not been changed. The PC also needs
  192.168.2.101; see README for making it permanent.

## Implementation and performance (2026-12-25)

### Per core

625 MHz each, own 608 KB of L2. Sizes in KB (1024 bytes) from the linker maps, `build/c6472_*.map`;
"code" is our own (core 2: with ft8_lib's) + TI's run-time library. Data is nearly all sample buffers.
The first 17.5 KB of core 0, 24 KB of cores 2 and 4, and 44 KB of cores 3 and 5 are for the records between cores and are not in the table.

| Core | Image | Job | Code | Tables | Data | Stack, heap | L2 free | Load, live | Load, board test |
|---|---|---|---|---|---|---|---|---|---|
| 0 | net | Filter bank, FM, squelch, Ethernet | 36 + 8 | 8 | 523, and 106 of shared RAM | 8 | 1.5 | 64% | 166 of 260 cycles per sample |
| 1 | net, the same | 1200 baud: APRS, ISS, identification on 144.950 | - | - | - | - | 1.5 | 2.5% | 2.7% |
| 2 | ft8 | FT8 | 29 + 12 | 15 | 430, and 363 of shared RAM | 16 | 81 | 3-8% | 2.3 and 3.3 s of each 15 s, full band |
| 3 | cwrx | CW, CTCSS, calls, digital voice and MSK144 | 51 + 19 | 4 | 426 | 16 | 46 | 13%, searching noise | CW 2.4%, CTCSS, calls and digital voice on four FM channels 6 to 7%, MSK144 8.1 to 9.2% |
| 4 | ssb | SSB tuning | 15 + 10 | 9 | 531 | 16 | 3 | 9% | 9.2% |
| 5 | qpsk | 3600 baud packet and WSPR | 33 + 18 | 3 | 416, and 265 of shared RAM | 16 | 78 | 40%, searching noise | Packets 10.4% on clean signals, WSPR 4.6% with three stations |

- Core 0 must keep up with every sample: 625 MHz / 2.4 MS/s = 260 cycles. The others work on blocks and may lag.
- Largest buffers of core 0: audio ring 96 KB (`MON_RING` 150 blocks: 3.8 s with only SSB, which is always sent; less with each open channel), I/Q of the channels 95, FM history 51,
  Ethernet 98, `netapp.c` 54, `packet.c` 51 (used on core 1).
- No `printf` in the net image: with its heap and buffers it took 34 KB. `run_net.js` reads `g_done` instead. The
  bench, APRS and CW programs still print; `build.py` gives them a heap of 8 KB.
- `--gen_func_subsections=on` in `build.py`: the linker leaves out functions that nobody calls (ft8_lib, `kernels.c`).
- A recorded channel costs 4 KB and almost no time. All 51 places (`MON_CH`: 43 channels, 7 decoders, 1 beacon) are taken; `MON_VOICE` of them have a row of FM history, 1.4 KB, and core 0 is nearly
  full. For more, raise it and lower `MON_RING` by 6 for each. If `MON_RING` is changed, the number in `fetch_audio()` in `radiolog.py` must stay 10 below it.
- RAM shared by all cores: 768 KB at 0x00200000 (SPRS612G section 5.1), 34 KB free (core 2 has the first half, core 5 266 KB of the second, core 0 the last 118 KB and the 20 KB that core 2 leaves, for `keyup.c` and `weak.c`: `KU_ROWS` must be at least `MON_VOICE`). DDR2 is not used: slow without cache.
- Core 4 is short of memory, not of time. Cores 2, 5 and 3 have the most room.
- Compiler: cl6x 8.5.0, `-mv6400+ -O3`. Only `monitor.c` and `kernels.c` use intrinsics; the rest is plain C.

### How it is built

- Filter bank (`mon_run()`), every 96 samples: `fold()` weights 16 x 192 samples (3072 taps, `_dotp2`), six radix-2
  Stockham stages and one radix-3 (`_cmpyr1`, `_avg2`; halved at each stage, no bit reversal). Output 192 steps at
  25 kS/s, blocks of 640 = 25.6 ms. All steps are always computed, so the load does not depend on the number of channels.
- Between cores (`share.c`, `rxlink.h`): the sender writes the record straight into the receiver's L2, check sum last;
  the reader takes it only if the sum is right. No locks, no interrupts. Fixed addresses, kept free by the linker files.
- FT8: spectrum -> ft8_lib finds up to 200 candidates -> `ft8fine.c`: move to 0 Hz, 25 samples per symbol, 1 to 3
  symbols added in phase, layered min-sum LDPC in integers -> message taken out of the samples -> 3 passes in all.
- 3600 baud: 5 kHz filter -> FM detector -> three receivers -> sync word search -> carrier and clock by symbol -> IL2P,
  Reed-Solomon with errors, then with the least sure bytes as unknown.
- 1200 baud: FM detector (after a 5.5 kHz filter, not for the ISS) -> two tone correlators over 13 samples -> three
  tone balances -> clock, HDLC, CRC.
- SSB: pitch and tuning from the spacing of the harmonics, over 6 s kept in memory. CW: `cw.c`, four decoders.
- Integers for the signal paths (floating point only for plain sums, levels and the CW decoder), so that PC and board give the same hash or text.

### Optimisations, with what they gave

| Change | Before | After |
|---|---|---|
| FT8: phase, own LDPC, subtraction | 13 of 18 and 17 of 20 messages of WSJT-X | 16 and 18 |
| The same, synthetic at -19 dB | 7 of 18 | 18 of 18 |
| The same, time on the board, full band | 6.6 s of 15 | 3.3 s |
| 3600 baud: filters for the noise, erasures, waiting for a right CRC, carrier tracking: a missed real packet with more noise | 4 of 30 | 29 of 30 |
| The same, another real packet | 19 of 30 | 30 of 30 |
| The same, synthetic at 4 dB | 12 of 48 | 46 of 48 |
| Dongle gain 25 -> 36 dB: EI4FNB over the noise | 14 dB | 18 dB |
| 1200 baud: window 10 -> 13 samples, filter before the detector | real identifications had wrong bits | decoded live |
| No printing in the net image: free memory of core 0 | 7 KB | 41 KB (2.5 with the 8 channels added after) |
| Functions nobody calls left out: free memory of cores 2, 3 and 5 | 63, 229, 331 KB | 81, 237, 334 KB |
| Page: 304 answers and gzip, each viewer | 340 kB/s | 2 kB/s |

- Tried and dropped: repairing one bit of an identification by its CRC. The short tone window was the real cause.
- Still possible: a cheaper noise search on core 5. It would save load only; nothing waits for it.
- Judge a change with `net-board` and, for the decoders, with recordings of real signals and with plain noise.

## Ethernet hardware

- Sources: SPRUEF8F (EMAC/MDIO), SPRUEG3 (PSC), SPRS612G. Cite them.
- Lower port = EMAC0, RGMII, PHY address 24 (ID 0141:0cd4, Marvell). Its power
  is LPSC8 = MDSTAT7/MDCTL7. The demo leaves EMAC0 and the PHY set up; our
  driver writes nothing to the PHY. Not tried with SW2 set to skip the demo.
- A debugger reset does NOT stop the EMAC. `run_net.js` and `emac_init()` stop
  the demo's DMA first; the USB-only programs do not.
- MAC 00:24:BA:7A:85:E0 is the one the demo answers with.

- `tests/aprs_expected.txt` - frames (hex, no FCS) Direwolf decodes from the
  recording. The PC and DSP must also print the same `CHECK` line
- `recordings/` (git-ignored): SigIDWiki APRS IQ, SDR# WAV, 16-bit I/Q, 39062 S/s,
  18.8 s, tuned 145.070 MHz. FM-demodulated on the PC, Direwolf decodes 5 packets

## Tools

- CCS 21.1 in `D:\ti\ccs2110\ccs`. It has the EVMC6472 board files, its GEL
  files and compiler 8.5.0 (`tools/compiler/ti-cgt-c6000_8.5.0.LTS`).
- `debug/evmc6472.ccxml`: XDS100v1 probe (xds100serial reports TIT3OGKQ,
  "XDS100+RS232 V1.0") with the EVMC6472 board.
- Fallback only: `D:\Downloads\CCS7.3.0.00019_win32.zip` (compiler 8.1.4).
- Second PC (from 2026-12-24): CCS 21.1 in `C:\ti\ccs2110\ccs`, Python 3.13 only
  (use `py -3.13` for `py -3.9`), no C compiler for the PC tests. XDS100 serial
  port is COM8. `build.py` and `web/server.py` find CCS on C: or D:. A Nooelec
  NESDR SMArt v5 (RTL-SDR, serial 01582149) with a 2 m antenna is connected.
- CCS somewhere other than `D:\ti\ccs2110\ccs`: set `CCS_ROOT` for
  `web/server.py` and `C6X_CGT` for `build.py`. See README "Another PC".
- On connect to core 0, `evmc6472.gel` resets the chip and sets the PLL to x25:
  25 MHz input, 625 MHz CPU. It also sets up DDR2. Cores 1-5 only get a memory
  map, so connect core 0 first.

## Rules

- Git: this folder is a clone of github.com/nolanke/Signals-Intelligence (public since 2026-12-25: nothing private in any commit), inside another repository that is
  not its own. Run git here, not in the folder above. Commit or push only when asked. Commits
  carry only the user's name. Licence: GPL v3 (`LICENSE`); code added from elsewhere must allow that. `recordings/` and `build/` stay out.
- This PC overheats: on 2026-12-24 it shut down with two test suites, cl6x and
  Whisper running together. Run one heavy job at a time.
- Heavy work on this PC also makes the dongle lose bytes (7 slips in 5 minutes during a
  build and tests). Stop the dashboard for `net-test`, and start it again after.
- Before stopping the dashboard, look at `report` in `/api/ft8`: stations waiting for PSK
  Reporter are lost by a restart.
- Take register addresses from TI SPRS612G (C6472 data manual) and cite it.
  Never guess one.
- Do not change the PLL or core voltage from the program. The safe speed depends
  on the chip's speed grade. The board's GEL file sets the clock.
- Do not write to NAND or the I2C EEPROM without asking. NAND holds the working
  factory demo.
- Write C89. Use `int32_t` and similar types, not `long`.
- Each kernel needs an expected value from the separate Python model in
  `build.py`, so that a wrong result fails.
- PC tests do not check timing, the linker file, `platform_c6472.c` or the
  `_TMS320C6X` code paths. Say so when reporting.

## Board

- USB debug: onboard XDS100, USB ID 0403:A6D0. Its serial port was COM21. It is
  not known whether the DSP can use that port.
- Power: 12 V DC at J6. Connect cables before switching on.
- Switches: SW1 has 6, 7, 8 ON; SW3 (user) is all OFF. SW2 selects the boot:

| SW2 ON | Boots | Seen on 2026-12-24 |
|---|---|---|
| 2, 5 | Self-test from I2C EEPROM | D1 and D2 stay lit: does not load |
| 1, 2, 5 | Demo from NAND | D1 and D2 go off: boots |

- The demo serves `http://192.168.2.100` from the lower Ethernet port. The PC
  needs 192.168.2.101/24.
- The HPI connector (J1) is broken at the pin 79/80 end, with bent contacts that
  may touch. Check this first if the board starts misbehaving.
- The fan stands upright on the yellow pad, facing the heatsink.

## Status

- [x] Results correct on the PC
- [x] DSP boots from NAND (LEDs only)
- [x] Demo web page opened in Chrome at 192.168.2.100, 2026-12-24 (MAC 00:24:BA:7A:85:E0)
- [ ] Power supply label checked for 12 V and current rating
- [x] Input clock is 25 MHz (`CLKIN1FREQ` in TI's `evmc6472.gel`)
- [x] CCS installed; connects over XDS100, device ID 0x3009102F, GEL sets PLLs
- [x] Built with `cl6x` 8.5.0
- [x] Run on the board, core 0, 2026-12-24: ALL PASS, `g_done` = 1. PLL x25
- [ ] CPU clock confirmed. The PC timed the check at 23.3 s = 600 MHz, against
  625 MHz expected. The 4% gap may be debugger delay; time it with a stopwatch
- [x] Built and run from the second PC, 2026-12-24: ALL PASS, PC-timed 605 MHz
- [x] APRS receiver on the board, core 0, 2026-12-24: 5 of 5 Direwolf frames,
  CHECK audio 7a16e8aa soft 60ad530a (same as PC). 145.5 cycles per input
  sample, 70.2 of it reading uncached DDR2: 110 times real time
- [x] CW decoder on the board, core 0, 2026-12-24: same texts as the PC.
  85.1 cycles per sample at 12 kHz, 45.5 of it reading DDR2
- [x] Old test web page (since replaced), 2026-12-24: all three tests ran on the
  board from it and pass; page checked in Edge at 1280 px and 375 px, light
  and dark
- [x] Own Ethernet driver on the board, 2026-12-24: ARP, ping, UDP. Recording
  over UDP in 0.67 s: 5 of 5 frames, same CHECK as USB, 125 cycles per sample;
  synthetic RTL-SDR packet decoded, down-converter equal to the Python model
- [x] Live RTL-SDR samples to the DSP, 20 s at 1.25 MS/s: none lost, 4.7% load
- [x] APRS decoder on core 1, synthetic packets through core 0, 2026-12-24
- [x] A live APRS packet decoded off the air, 2026-12-24: EI2LLP on 144.800
- [x] A packet from a satellite on 145.825, 2026-12-25 17:01: DL7NDR relayed by DP0SNX, SONATE-2, 18 degrees high
- [ ] A packet from the ISS on 145.825
- [x] 3600 baud packet on 144.950: a real burst, EI4FNB, saved off the air and decoded by the PC
  build, 2026-12-25
- [x] The same decoder on core 5 of the board, 2026-12-25: 15 of 15 synthetic packets, as on the PC
- [x] A 3600 baud packet decoded live by the board, 2026-12-25 01:04: EI4FNB-7, but its CRC was not seen as right
- [x] A real 1200 baud identification of EI4FNB, saved off the air, decoded by the PC build, 2026-12-25
- [x] The same live, 2026-12-25 01:24
- [x] A packet taken by the OARC map, 2026-12-25 01:54: EI4FNB-7
- [x] FT8 with phase and subtraction on the board, 2026-12-25: the same messages as on the PC
- [ ] The same off the air
- [x] Monitor on the board: test signals sorted correctly (voice kept; CW, tone and
  plain carrier dropped), 2026-12-24
- [x] Live on 2 m from the dashboard, 2026-12-24: transmissions on V17 recorded,
  27% of core 0, no packets lost
- [ ] Monitor started by itself after a real restart of the PC
- [x] EI2SBR CW identification, recorded off the air 2026-12-24, is dropped when
  replayed through the filter; voice recordings of that day are unchanged
- [ ] The same seen live
- [x] 24-hour waterfall under the band chart, and selecting a frequency in either, 2026-12-24
- [x] Export: 164 real recordings, all check sums right, 2026-12-24
- [x] Active-frequency list, band chart and transcripts live, 2026-12-24
- [ ] Web page served by the board itself (needs TCP/HTTP)
- [ ] CW decoder tried on a real recording
- [x] USB demodulator on the board, synthetic voice, 2026-12-24
- [x] 2.4 MS/s live, 2026-12-24: 8 minutes, none lost, no false slip corrections
- [x] FT8 on core 2 of the board, 2026-12-24: same messages as the PC; and three through
  the whole chain from synthetic 2.4 MS/s samples (0, -10 and -17 dB)
- [x] FT8 decoded off the air, 2026-12-24: GW4VXE, G4UJS and others
- [x] PSK Reporter packet read correctly by its test listener, 2026-12-24
- [x] A real report shown on the PSK Reporter map, 2026-12-24: G4UJS
- [x] ISS packets with the largest Doppler decoded on the board, synthetic, 2026-12-24
- [x] Page reached from the home network and, by its public address, over the internet
  route from this PC, 2026-12-24
- [x] Page opened from an external location, 2026-12-24, says the user
- [x] APRS-IS takes the login and a packet heard live, 2026-12-26 01:16: EI2LLP
- [ ] A packet passed on by us seen on aprs.fi
- [ ] A satellite reported to OscarWatch (tested only against a server of our own)
- [x] CTCSS on core 3 of the board, 2026-12-26: three synthetic tones under voice, same as the PC, and none from hum
- [x] MSK144 on core 3 of the board, 2026-12-26: three pings recorded off the air (WSJT-X's samples) and three synthetic, same as the PC
- [ ] MSK144 on 144.360 decoded off the air
- [x] WSPR on core 5 of the board, 2026-12-26: three synthetic stations down to -26 dB, same as the PC
- [ ] WSPR on 144.4905 decoded off the air
- [ ] A WSPR station reported to WSPRnet (tested only against a server of our own)
- [x] Digital voice recognised on core 3 of the board, 2026-12-26: DMR from a repeater and not, C4FM and D-STAR, synthetic, same as the PC
- [ ] Digital voice of a real station
- [x] DTMF, 1750 Hz and DCS on core 3 of the board, 2026-12-26: synthetic, same as the PC; 5.1% of core 3 with three channels, 6 to 7% with four
- [ ] DTMF, 1750 Hz or DCS of a real station, live
- [x] Weak carriers on repeater inputs, on core 0 of the board, 2026-12-26: two synthetic ones, same as the PC
- [x] A weak carrier on a repeater input, live, 2026-12-26: 2.5 s, below the squelch, the repeater came on too
- [x] Starts of transmissions on core 0 of the board, 2026-12-26: three synthetic ones, same as the PC
- [ ] Stations told apart by their fingerprints, by their starts, and by the spectrum of a bare carrier
- [x] A station heard on the input of a repeater
- [ ] An opening noticed live
- [x] A CTCSS tone of a real station, live, 2026-12-26: RV52 67.0 Hz at 09:33, RV59 110.9 Hz at 09:58
- [ ] A watch list email received
- [x] CW on core 3 of the board, 2026-12-24: synthetic stations, same as the PC, and one
  through the whole chain
- [x] SSTV: synthetic pictures in 36 modes, on the PC, 2026-12-25
- [x] Aircraft scatter from GB3NGI, live, 2026-12-26, in slices recorded that day, and noted by the monitor itself at 15:43
- [x] A flight named live, 2026-12-26: two sightings within 1.5 Hz and 0.01 Hz/s
- [x] Aircraft scatter compared with real flights, 2026-12-26, by ADS-B: one airliner in four parts of the carrier, 16:25 to 16:27, each within 1.3 Hz and 0.11 Hz/s of what its position and speed give
- [x] GB3NGI found in both cycles of a real recording, by the PC program, 2026-12-25: -10 dB
- [x] The same live, through the board, 2026-12-25 07:40: -7 dB
- [x] JT65B of GB3NGI decoded, 2026-12-26: 20 of 20 cycles recorded that day, by the PC program, and live at 15:08
- [ ] A meteor ping of GB3NGI, live
- [ ] A real SSTV picture, from 144.500 or a satellite
- [ ] CW on 144.050 decoded off the air
- [x] SSB tuning on core 4 of the board, 2026-12-24: synthetic voice at -1000, -370, 0, +640
  and +1000 Hz, 6 to 20 dB, tuned exactly, same audio as the PC; runs live, none lost or late
- [x] PC load and watch list hits on the page, live, 2026-12-24
- [ ] A real SSB contact on 144.300 recorded
- [x] Switching to 144.330 and back live on the board, and a synthetic voice there, 2026-12-25
- [ ] The net on 144.330 recorded

CW sweep, 10 seeds, 2026-12-24: case 1 (25 WPM, 15 dB) 10/10 exact; case 2
(30 WPM, 10 dB, 50% fading) 5/10, CER 2.4%; case 3 (15 WPM, 10 dB, 15% jitter,
tone 760 Hz) 8/10, CER 1.9%; case 4 (6 dB, 60% fading) CER 48%.

Best cycles on 2026-12-24: dot C 543, dot SIMD 542, FIR 4998, FFT 101963,
matrix 21163, copy 15630, CRC 17441.

Monitor, 2026-12-24: board and PC audio hash equal (62f88d95, SSB 667bf1cd); 154 cycles per
sample with 8 signals, 260 available at 2.4 MS/s. Nearly all of it is the filter
bank, so fewer channels do not lower the load. Lower sideband down 35 dB.
The activity list takes 17 of the cycles.

Tick an item only when it has been seen to work, not before.
