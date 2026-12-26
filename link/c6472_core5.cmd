/* Core 5's program: as c6472_core3.cmd, the second row of blocks being for wsprx.c. In its own L2 (SPRS612G table 2-2),
   and 272 KB of SL2, one RAM for all cores (SPRS612G section 5.1, port 1); core 2 has the first half, core 0 the rest (c6472.cmd). */
-stack 0x4000
-heap  0x100
MEMORY
{
    FTIN: origin = 0x00801000, length = 0x00005080
    WPIN: origin = 0x00806100, length = 0x00005080
    LL2:  origin = 0x0080B200, length = 0x0008CE00
    SL2:  origin = 0x00260000, length = 0x00044000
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
