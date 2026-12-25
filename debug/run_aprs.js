/* Load build/c6472_aprs.out on core 0 and build/iq.bin into DDR2 at
   0xE0000000, run the APRS receiver, then compare its frames with
   tests/aprs_expected.txt (Direwolf). Resets the DSP through the GEL file. */
const { join } = require("path");
const fs = require("fs");
const LOG = join(__dirname, "../build/aprs_console.txt");
const ds = initScripting({ suppressMessages: true });
ds.setScriptingTimeout(900000);
try {
    ds.configure(join(__dirname, "evmc6472.ccxml"));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    s.memory.loadProgram(join(__dirname, "../build/c6472_aprs.out"));
    const t0 = Date.now();
    s.memory.loadBinary(0xE0000000, join(__dirname, "../build/iq.bin"));
    console.log("Loaded build/iq.bin into DDR2 in " + ((Date.now() - t0) / 1000).toFixed(1) + " s");
    s.cio.beginCapture(LOG, false);
    let out = "";
    s.target.run(false);
    const end = Date.now() + 300000;
    while (!/DONE/.test(out) && Date.now() < end) {
        sleep(200);
        try { out = fs.readFileSync(LOG, "utf8"); } catch (e) { }
    }
    sleep(500);
    if (!s.target.isHalted()) s.target.halt();
    s.cio.endCapture();
    out = fs.readFileSync(LOG, "utf8");
    console.log(out);
    const done = s.expressions.evaluate("g_done");
    console.log("g_done =", done, "(1 = finished, 3 = not a C6472, 4 = no IQ image)");
    const want = fs.readFileSync(join(__dirname, "../tests/aprs_expected.txt"), "utf8")
        .split(/\r?\n/).filter(l => l && l[0] !== "#");
    const got = out.split(/\r?\n/).filter(l => l.startsWith("HEX ")).map(l => l.slice(4).trim());
    const found = want.filter(w => got.includes(w)).length;
    console.log("Direwolf frames found: " + found + " of " + want.length +
                "; extra frames: " + got.filter(g => !want.includes(g)).length);
    console.log(found === want.length ? "APRS RESULT MATCHES DIREWOLF" : "APRS RESULT DOES NOT MATCH");
    if (found !== want.length) process.exitCode = 1;
    if (Number(done) !== 1) process.exitCode = 1;
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
