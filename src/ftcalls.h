/* For the programs that turn 77 bits into text with ft8_lib: ft8.c, mkrx.c. C99, as the library is. */
#ifndef FTCALLS_H
#define FTCALLS_H
#include <string.h>
#include "ft8/message.h"
#define CALLS  256
static struct { uint32_t n22; char call[12]; } h_call[CALLS];
static int h_n;

/* Callsigns heard in full, to put in place of the hashes in later messages. */
static void save_hash(const char *call, uint32_t n22)
{
    int i;
    for (i = 0; i < CALLS; i++) if (h_call[i].call[0] && h_call[i].n22 == n22) break;
    if (i == CALLS) { i = h_n; h_n = (h_n + 1) % CALLS; }
    h_call[i].n22 = n22;
    strncpy(h_call[i].call, call, 11);
    h_call[i].call[11] = 0;
}

static bool lookup_hash(ftx_callsign_hash_type_t type, uint32_t hash, char *call)
{
    int sh = type == FTX_CALLSIGN_HASH_22_BITS ? 0 : type == FTX_CALLSIGN_HASH_12_BITS ? 10 : 12, i;
    for (i = 0; i < CALLS; i++) {
        if (h_call[i].call[0] && h_call[i].n22 >> sh == hash) { strcpy(call, h_call[i].call); return true; }
    }
    return false;
}
static ftx_callsign_hash_interface_t k_hash = { lookup_hash, save_hash };
#endif
