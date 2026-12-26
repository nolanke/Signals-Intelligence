/* Core 3's program: as c6472_rx.cmd, with a second row of blocks from core 0, for mkrx.c. In its own L2 (SPRS612G table 2-2). The first 4 KB are
   for the audio of tone.c on core 3, then come the blocks core 0 writes: see src/rxlink.h. SL2 is one RAM for all cores
   (SPRS612G section 5.1, port 1); core 2 has the first half, core 5 most of the second. */
-stack 0x4000
-heap  0x100
MEMORY
{
    FTIN: origin = 0x00801000, length = 0x00005080
    MKIN: origin = 0x00806100, length = 0x00005080
    LL2:  origin = 0x0080B200, length = 0x0008CE00
    SL2:  origin = 0x00200000, length = 0x00060000
}
SECTIONS
{
    .text > LL2
    .switch > LL2
    .const > LL2
    .cinit > LL2
    .init_array > LL2
    .rodata > LL2
    .neardata > LL2
    .bss > LL2
    .fardata > LL2
    .far > LL2
    .stack > LL2
    .sysmem > LL2
    .cio > LL2
    .shared > SL2, type = NOINIT
}
