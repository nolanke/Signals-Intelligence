/* Look at the Ethernet hardware on core 0: device pins, clocks, power, EMAC0
   settings and PHY registers. Only writes MDIO read commands. Connecting resets the DSP through the GEL file.
   Addresses: SPRS612G tables 2-2, 7-3, 7-33; MDIO offsets: SPRUEF8F table 21. */
const { join } = require("path");
const ds = initScripting({ suppressMessages: true });
ds.setScriptingTimeout(60000);
try {
    ds.configure(join(__dirname, "evmc6472.ccxml"));
    const s = ds.openSession(/C64XP_A/);
    s.target.connect();
    const rd = a => Number(s.memory.readOne(a, 32)) >>> 0;
    const show = (n, a) => { try { console.log(n.padEnd(12), "0x" + a.toString(16), "0x" + rd(a).toString(16).padStart(8, "0")); }
        catch (e) { console.log(n.padEnd(12), "0x" + a.toString(16), "unreadable:", String(e.message || e).split("\n")[0]); } };
    show("DEVSTAT", 0x02A80000); show("DEVCTL", 0x02A80200);
    show("PLL2 CTL", 0x029C0100); show("PLL2 STAT", 0x029C013C);
    show("PLL2 DIV2", 0x029C011C);
    for (let i = 0; i < 16; i++) show("MDSTAT" + i, 0x02AE0800 + 4 * i);
    for (let i = 0; i < 16; i++) show("MDCTL" + i, 0x02AE0A00 + 4 * i);
    show("MDIO VER", 0x02C81800); show("MDIO CTRL", 0x02C81804);
    show("MDIO ALIVE", 0x02C81808); show("MDIO LINK", 0x02C8180C);
    show("EMAC0 TXID", 0x02C80000); show("EMAC1 TXID", 0x02CC0000);
    /* EMAC0, SPRUEF8F table 36 */
    for (const [n, o] of [["TXCONTROL", 4], ["RXCONTROL", 0x14], ["RXMBPENABLE", 0x100], ["RXUNICAST", 0x104],
        ["RXMAXLEN", 0x10C], ["RXBUFOFF", 0x110], ["MACCONTROL", 0x160], ["MACSTATUS", 0x164], ["FIFOCONTROL", 0x16C],
        ["MACCONFIG", 0x170], ["SRCADDRLO", 0x1D0], ["SRCADDRHI", 0x1D4], ["RXGOOD", 0x200], ["RXCRCERR", 0x210],
        ["TXGOOD", 0x234], ["TX0HDP", 0x600], ["RX0HDP", 0x620], ["RX0CP", 0x660]]) show(n, 0x02C80000 + o);
    /* PHY registers 0-31 through USERACCESS1, SPRUEF8F 2.8.2.3 */
    const UA = 0x02C81888, alive = rd(0x02C81808);
    for (let p = 0; p < 32; p++) {
        if (!((alive >>> p) & 1)) continue;
        const v = [];
        for (let r = 0; r < 32; r++) {
            s.memory.write(UA, 0x80000000 + r * 0x200000 + p * 0x10000, 32);
            let x, k = 0;
            do { x = rd(UA); } while (x >= 0x80000000 && ++k < 50);
            v.push((x & 0x20000000) ? (x & 0xFFFF).toString(16).padStart(4, "0") : "----");
        }
        console.log("PHY " + p + ": " + v.slice(0, 16).join(" ") + "\n        " + v.slice(16).join(" "));
    }
    s.target.disconnect();
} catch (e) { console.error("FAILED:", e.message || e); process.exitCode = 1; }
ds.shutdown();
