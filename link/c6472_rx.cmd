/* The programs of cores 2 to 5, each in its own L2 (SPRS612G table 2-2). The first 4 KB are
   for the audio of tone.c on core 3, then come the blocks core 0 writes: see src/rxlink.h. SL2 is one RAM for all cores
   (SPRS612G section 5.1, port 1); core 2 has the first 364 KB, core 0 the rest of that half, core 5 most of the second (c6472_core5.cmd), core 0 its end (c6472.cmd), so caches need no care. */
-stack 0x4000
-heap  0x100
MEMORY
{
    FTIN: origin = 0x00801000, length = 0x00005080
    LL2:  origin = 0x00806100, length = 0x00091F00
    SL2:  origin = 0x00200000, length = 0x0005B000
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
