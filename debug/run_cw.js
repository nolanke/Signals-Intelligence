/* Load build/c6472_cw.out on core 0 and build/cw.bin into DDR2 at
   0xE0000000, run the CW decoder, then check that it printed exactly what the
   PC printed (build/cw_pc.txt, from build.py cw-test). Resets the DSP through
   the GEL file. */
const { join } = require("path");
const fs = require("fs");
const LOG = join(__dirname, "../build/cw_console.txt");
const ds = initScripting({ suppressMessages: true });
ds.setScriptingTimeout(900000);
try {
    ds.configure(join(__dirname, "evmc6472.ccxml"));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    s.memory.loadProgram(join(__dirname, "../build/c6472_cw.out"));
    const t0 = Date.now();
    s.memory.loadBinary(0xE0000000, join(__dirname, "../build/cw.bin"));
    console.log("Loaded build/cw.bin into DDR2 in " + ((Date.now() - t0) / 1000).toFixed(1) + " s");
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
    console.log("g_done =", done, "(1 = finished, 3 = not a C6472, 4 = no CW image)");
    const lines = t => t.split(/\r?\n/).filter(l => /^CW \d+: /.test(l));
    let pc = [];
    try { pc = lines(fs.readFileSync(join(__dirname, "../build/cw_pc.txt"), "utf8")); }
    catch (e) { console.log("No build/cw_pc.txt: run build.py cw-test for the PC comparison"); }
    const dsp = lines(out);
    const same = pc.length > 0 && pc.length === dsp.length && pc.every((l, k) => l === dsp[k]);
    console.log(same ? "DSP TEXT SAME AS PC" : "DSP TEXT DIFFERS FROM PC:\n" + pc.join("\n"));
    if (!same) process.exitCode = 1;
    if (Number(done) !== 1) process.exitCode = 1;
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
