/* Load build/c6472_bench.out on core 0 over the onboard XDS100 and run it.
   The PC times the START/STOP clock check, so no stopwatch is needed. */
const { join } = require("path");
const fs = require("fs");
const LOG = join(__dirname, "../build/console.txt");
const ds = initScripting({ suppressMessages: true });
ds.setScriptingTimeout(180000);
try {
    ds.configure(join(__dirname, "evmc6472.ccxml"));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    s.memory.loadProgram(join(__dirname, "../build/c6472_bench.out"));
    s.cio.beginCapture(LOG, false);
    let out = "", start = 0, stop = 0;
    const poll = () => {
        let t = ""; try { t = fs.readFileSync(LOG, "utf8"); } catch (e) { }
        if (t) out = t;
        if (!start && /START\r?\n/.test(out)) start = Date.now();
        if (!stop && /STOP\r?\n/.test(out)) stop = Date.now();
    };
    s.target.run(false);
    const end = Date.now() + 120000;
    while (!stop && Date.now() < end) { sleep(20); poll(); }
    sleep(1500);
    if (!s.target.isHalted()) s.target.halt();
    poll();
    s.cio.endCapture();
    console.log(out);
    const done = s.expressions.evaluate("g_done");
    console.log("g_done =", done, "(1 = pass, 2 = wrong result, 3 = not a C6472)");
    const m = out.match(/CPU MHz = (\d+) \/ seconds/);
    if (m && start && stop) {
        const sec = (stop - start) / 1000;
        console.log("PC-timed: " + sec.toFixed(2) + " s, CPU = " + (Number(m[1]) / sec).toFixed(1) + " MHz");
    }
    if (Number(done) !== 1) process.exitCode = 1;
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
