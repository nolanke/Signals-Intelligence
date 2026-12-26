/* Everything in the core's own L2, so the same image can run on any core.
   Address and size: SPRS612G table 2-2. L1P and L1D are used as cache.
   Cores 2 to 5 write to the first 17.5 KB of core 0: see src/rxlink.h. */
-stack 0x2000
/* SL2 is one RAM for all cores (SPRS612G section 5.1, port 1): this is the end of it, behind core 5's part (c6472_core5.cmd),
   and SL2B what core 2 leaves of its half (c6472_rx.cmd). Only core 0 uses them, for keyup.c and weak.c. */
/* The heap is for printf; build.py sets its size. */
MEMORY
{
    LL2: origin = 0x00804600, length = 0x00093A00
    SL2:  origin = 0x002A2800, length = 0x0001D800
    SL2B: origin = 0x0025B000, length = 0x00005000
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
    .shared2 > SL2B, type = NOINIT
}
