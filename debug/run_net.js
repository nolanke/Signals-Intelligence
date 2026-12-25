/* Load build/c6472_qpsk.out on core 5 (3600 bit/s packet), build/c6472_ssb.out on core 4 (SSB), build/c6472_cwrx.out on core 3 (CW), build/c6472_ft8.out on core 2 (FT8)
   and build/c6472_net.out on cores 1 (packet decoder) and 0, start them and leave them running, so the board can be used over Ethernet without the USB link. Writes only to RAM and
   registers; the factory demo in NAND comes back after a power cycle. */
const { join } = require("path");
const ds = initScripting({ suppressMessages: true });
ds.setScriptingTimeout(60000);
try {
    ds.configure(join(__dirname, "evmc6472.ccxml"));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    /* The demo's EMAC survives the debugger's reset. Stop it receiving into
       memory before the program is loaded (RXUNICASTCLEAR, RXMBPENABLE). */
    s.memory.write(0x02C80108, 0xFF, 32);
    s.memory.write(0x02C80100, 0, 32);
    const s1 = ds.openSession(/C64XP_B/);       /* after core 0: its GEL file resets the chip */
    s1.target.connect();
    s1.memory.loadProgram(join(__dirname, "../build/c6472_net.out"));
    s1.target.run(false);
    const s2 = ds.openSession(/C64XP_C/);
    s2.target.connect();
    s2.memory.loadProgram(join(__dirname, "../build/c6472_ft8.out"));
    s2.target.run(false);
    const s3 = ds.openSession(/C64XP_D/);
    s3.target.connect();
    s3.memory.loadProgram(join(__dirname, "../build/c6472_cwrx.out"));
    s3.target.run(false);
    const s4 = ds.openSession(/C64XP_E/);
    s4.target.connect();
    s4.memory.loadProgram(join(__dirname, "../build/c6472_ssb.out"));
    s4.target.run(false);
    const s5 = ds.openSession(/C64XP_F/);
    s5.target.connect();
    s5.memory.loadProgram(join(__dirname, "../build/c6472_qpsk.out"));
    s5.target.run(false);
    s.memory.loadProgram(join(__dirname, "../build/c6472_net.out"));
    s.expressions.evaluate("g_done = 0");       /* a value left from before must not count */
    s.target.run(false);
    let done = 0, link = 0;
    const end = Date.now() + 10000;
    while (!done && Date.now() < end) {         /* the program prints nothing: see net_main.c */
        sleep(300);
        s.target.halt();
        done = Number(s.expressions.evaluate("g_done"));
        link = Number(s.expressions.evaluate("g_link"));
        s.target.run(false);
    }
    console.log(done === 1 ? "Ethernet running at 192.168.2.100, PHY link bits " + (link >>> 0).toString(16).padStart(8, "0")
        : done === 3 ? "Not a C6472" : done ? "Ethernet did not start: code " + (done - 10) : "The DSP program did not start in 10 s");
    if (done !== 1) process.exitCode = 1;
    s5.target.disconnect();
    s4.target.disconnect();
    s3.target.disconnect();
    s2.target.disconnect();
    s1.target.disconnect();
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
