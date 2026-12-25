/* All hardware access. Addresses: TI SPRS612G (TMS320C6472 data manual).
   This file never changes the PLL: the safe speed depends on the device
   speed grade and on the core voltage. The board's GEL file sets it. */
#include <c6x.h>
#include "platform.h"

#define REG(a)     (*(volatile uint32_t *)(a))
#define DEVICE_ID  REG(0x02A80008u)   /* section 3.10, reads 0x0009102F */
#define PLLCTL     REG(0x029A0100u)   /* bit 0 = PLLEN */
#define PLLM       REG(0x029A0110u)   /* bits 4:0, multiplier = value + 1 */
#define L1PCFG     REG(0x01840020u)
#define L1DCFG     REG(0x01840040u)
#define L1_ALL_CACHE 4u               /* figures 5-2, 5-3: mode 100b = 32K */

int platform_init(platform_info_t *info)
{
    info->core = DNUM;
    info->device_id = DEVICE_ID;
    if ((info->device_id & 0x0FFFFFFFu) != 0x0009102Fu) return 0;

    info->pll_on = PLLCTL & 1u;
    info->pll_mult = info->pll_on ? (PLLM & 0x1Fu) + 1u : 1u;

    /* Nothing is linked into L1 memory, so all of it can be cache. */
    L1PCFG = L1_ALL_CACHE;
    info->l1p_cfg = L1PCFG;           /* read back: waits for completion */
    L1DCFG = L1_ALL_CACHE;
    info->l1d_cfg = L1DCFG;

    TSCL = 0;                         /* any write starts the counter */
    return 1;
}

uint32_t cycles_now(void) { return TSCL; }

/* Core n's L2 at 0x00800000 is at 0x1n800000 for all cores (SPRS612G memory map).
   Writes from outside keep that core's L1D right by snooping (SPRU871K 4.3.8). */
void *core_addr(void *p, int core)
{
    return (void *)((uint32_t)p | 0x10000000u | (uint32_t)core << 24);
}

/* DDR2 starts at 0xE0000000 (SPRS612G memory map, "CE0-CE1 DDR2 SDRAM").
   The board's GEL file sets up DDR2 on connect; debug/run_aprs.js loads
   build/iq.bin there. DDR2 is not cached: MAR224 is left as reset. */
const uint32_t *iq_image(void) { return (const uint32_t *)0xE0000000u; }
