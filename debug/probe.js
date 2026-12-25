/* Connect to core 0 and read the device ID. Runs the board's GEL file, which
   resets the DSP. Loads nothing. */
const { join } = require("path");
const ds = initScripting();
ds.setScriptingTimeout(60000);
try {
    console.log(ds.configure(join(__dirname, "evmc6472.ccxml")));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    console.log("session members:", Object.keys(s), Object.keys(s.cio || {}), Object.keys(s.target));
    console.log("device ID 0x" + Number(s.memory.readOne(0x02A80008, 32)).toString(16));
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
