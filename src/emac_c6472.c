/* EMAC0 driver. Module bases: SPRS612G table 2-2 and table 7-3. Register
   offsets and bits: SPRUEF8F (EMAC/MDIO guide) tables 21, 36, 57, 65, 66 and
   sections 2.5, 2.12.2, 2.15, 2.16.4. Power sequence: SPRUEG3 section 4.2.
   The PHY is left as the board set it up; nothing is written to it. */
#include <c6x.h>
#include "emac.h"

#define REG(a)       (*(volatile uint32_t *)(a))
#define DEVSTAT      REG(0x02A80000u)           /* bits 10:8 MACSEL0, 3 = RGMII */
#define PTCMD        REG(0x02AE0120u)
#define PTSTAT       REG(0x02AE0128u)
#define MDSTAT7      REG(0x02AE081Cu)           /* EMAC0 is LPSC8, register 7 */
#define MDCTL7       REG(0x02AE0A1Cu)
#define EMAC(o)      REG(0x02C80000u + (o))
#define MDIO_CONTROL REG(0x02C81804u)
#define MDIO_LINK    REG(0x02C8180Cu)
#define DESC_RAM     0x02C82000u                /* 8 KB descriptor memory */

#define TXCONTROL      EMAC(0x004u)
#define TXTEARDOWN     EMAC(0x008u)
#define RXCONTROL      EMAC(0x014u)
#define RXTEARDOWN     EMAC(0x018u)
#define TXINTMASKCLEAR EMAC(0x08Cu)
#define RXINTMASKCLEAR EMAC(0x0ACu)
#define MACINTMASKCLEAR EMAC(0x0BCu)
#define RXMBPENABLE    EMAC(0x100u)
#define RXUNICASTSET   EMAC(0x104u)
#define RXUNICASTCLEAR EMAC(0x108u)
#define RXMAXLEN       EMAC(0x10Cu)
#define RXBUFFEROFFSET EMAC(0x110u)
#define MACCONTROL     EMAC(0x160u)
#define MACSTATUS      EMAC(0x164u)
#define SOFTRESET      EMAC(0x174u)
#define MACSRCADDRLO   EMAC(0x1D0u)
#define MACSRCADDRHI   EMAC(0x1D4u)
#define MACHASH1       EMAC(0x1D8u)
#define MACHASH2       EMAC(0x1DCu)
#define MACADDRLO      EMAC(0x500u)
#define MACADDRHI      EMAC(0x504u)
#define MACINDEX       EMAC(0x508u)
#define TXHDP(n)       EMAC(0x600u + 4u * (n))
#define RXHDP(n)       EMAC(0x620u + 4u * (n))
#define TXCP(n)        EMAC(0x640u + 4u * (n))
#define RXCP(n)        EMAC(0x660u + 4u * (n))

#define F_SOP    0x80000000u
#define F_EOP    0x40000000u
#define F_OWNER  0x20000000u
#define F_EOQ    0x10000000u
#define F_RXERR  0x03EF0000u    /* jabber ... no match; bit 20 (control) is not an error */
#define TORN     0xFFFFFFFCu

typedef struct { volatile uint32_t next, buf, off_len, flags_len; } desc_t;

#define NRX 64
#define RXD ((desc_t *)DESC_RAM)
#define TXD ((desc_t *)(DESC_RAM + NRX * sizeof(desc_t)))

#pragma DATA_ALIGN(rx_buf, 128)
#pragma DATA_ALIGN(tx_buf, 128)
static uint8_t rx_buf[NRX][EMAC_BUF];
static uint8_t tx_buf[EMAC_BUF];
static int rx_head, rx_tail;
emac_stats_t g_emac;

/* Core-local L2 as the EMAC sees it: 0x1n800000 (SPRS612G table 2-2). L1D is
   kept coherent with DMA to L2 RAM by hardware (SPRU871). */
static uint32_t global(const void *p)
{
    return (uint32_t)p + 0x10000000u + ((uint32_t)DNUM << 24);
}

static void wait_cycles(uint32_t n)
{
    uint32_t t = TSCL;
    while (TSCL - t < n) { }
}

static int wait_for(volatile uint32_t *r, uint32_t mask, uint32_t want)
{
    uint32_t t = TSCL;
    while ((*r & mask) != want)
        if (TSCL - t > 20000000u) return 0;             /* 32 ms at 625 MHz */
    return 1;
}

/* The factory demo may have left the EMAC running: a debugger reset does not
   stop it. Stop its DMA before our memory is handed over. */
static int stop_old(void)
{
    uint32_t n;
    RXUNICASTCLEAR = 0xFFu;
    RXMBPENABLE = 0;
    if (RXCONTROL & 1u)
        for (n = 0; n < 8; n++) {
            RXTEARDOWN = n;
            if (!wait_for(&RXCP(n), 0xFFFFFFFFu, TORN)) return 0;
            RXCP(n) = TORN;
        }
    if (TXCONTROL & 1u)
        for (n = 0; n < 8; n++) {
            TXTEARDOWN = n;
            if (!wait_for(&TXCP(n), 0xFFFFFFFFu, TORN)) return 0;
            TXCP(n) = TORN;
        }
    RXCONTROL = 0;
    TXCONTROL = 0;
    MACCONTROL = 0;
    return 1;
}

int emac_init(const uint8_t mac[6])
{
    uint32_t n, hi, lo;

    if (((DEVSTAT >> 8) & 7u) != 3u) return 1;
    if ((MDSTAT7 & 0x1Fu) != 3u) {
        if (!wait_for(&PTSTAT, 1u, 0)) return 2;
        MDCTL7 = (MDCTL7 & ~0x1Fu) | 0x103u;            /* enable, out of reset */
        PTCMD = 1u;
        if (!wait_for(&PTSTAT, 1u, 0) || !wait_for(&MDSTAT7, 0x1Fu, 3u)) return 2;
    }
    if (!stop_old()) return 3;
    SOFTRESET = 1u;
    if (!wait_for(&SOFTRESET, 1u, 0)) return 4;

    for (n = 0; n < 8; n++) { TXHDP(n) = 0; RXHDP(n) = 0; }
    for (n = 0x200u; n <= 0x28Cu; n += 4u) EMAC(n) = 0;  /* statistics */

    hi = ((uint32_t)mac[3] << 24) | ((uint32_t)mac[2] << 16) | ((uint32_t)mac[1] << 8) | mac[0];
    lo = ((uint32_t)mac[5] << 8) | mac[4];
    for (n = 0; n < 32; n++) {
        MACINDEX = n;
        MACADDRHI = n ? 0 : hi;
        MACADDRLO = n ? 0 : (lo | 0x00180000u);         /* valid, match, channel 0 */
    }
    MACSRCADDRHI = hi;
    MACSRCADDRLO = lo;
    MACHASH1 = 0;
    MACHASH2 = 0;
    RXBUFFEROFFSET = 0;
    RXMAXLEN = 1518u;
    RXUNICASTCLEAR = 0xFFu;
    RXUNICASTSET = 1u;
    RXMBPENABLE = 0x2000u;                              /* broadcast to channel 0 */
    MACCONTROL = 0x00040081u;                           /* RGMII in-band, gigabit, full duplex */
    RXINTMASKCLEAR = 0xFFu;                             /* polled: no interrupts */
    TXINTMASKCLEAR = 0xFFu;
    MACINTMASKCLEAR = 3u;

    for (n = 0; n < NRX; n++) {
        RXD[n].next = n + 1 < NRX ? (uint32_t)&RXD[n + 1] : 0;
        RXD[n].buf = global(rx_buf[n]);
        RXD[n].off_len = EMAC_BUF;
        RXD[n].flags_len = F_OWNER;
    }
    TXD->flags_len = 0;
    rx_head = 0;
    rx_tail = NRX - 1;

    if (!(MDIO_CONTROL & 0x40000000u))
        MDIO_CONTROL = 0x41000000u | 165u;              /* same divider as the demo */

    RXHDP(0) = (uint32_t)RXD;
    RXCONTROL = 1u;
    TXCONTROL = 1u;
    MACCONTROL |= 0x20u;                                /* GMIIEN: start */
    wait_cycles(2000000u);                              /* 2.15.3: 2 ms before sending */
    return 0;
}

uint32_t emac_link(void) { return MDIO_LINK; }

void emac_release(void)
{
    desc_t *d = &RXD[rx_head];
    uint32_t flags = d->flags_len, next = d->next;

    d->next = 0;
    d->off_len = EMAC_BUF;
    d->flags_len = F_OWNER;
    RXD[rx_tail].next = (uint32_t)d;
    RXCP(0) = (uint32_t)d;
    /* The queue ran dry at this descriptor, and more were added after it. */
    if ((flags & F_EOQ) && next) { RXHDP(0) = next; g_emac.rx_restart++; }
    rx_tail = rx_head;
    if (++rx_head == NRX) rx_head = 0;
}

const uint8_t *emac_poll(uint32_t *len)
{
    for (;;) {
        uint32_t f = RXD[rx_head].flags_len;
        if (f & F_OWNER) return 0;
        if ((f & (F_SOP | F_EOP)) == (F_SOP | F_EOP) && !(f & F_RXERR)) {
            g_emac.rx++;
            *len = f & 0xFFFFu;
            return rx_buf[rx_head];
        }
        g_emac.rx_bad++;
        emac_release();
    }
}

uint8_t *emac_tx_buf(void)
{
    if (!wait_for(&TXD->flags_len, F_OWNER, 0)) g_emac.tx_timeout++;
    return tx_buf;
}

void emac_send(uint32_t len)
{
    if (TXHDP(0) != 0 && !wait_for(&TXHDP(0), 0xFFFFFFFFu, 0)) {
        g_emac.tx_timeout++;
        g_emac.macstatus = MACSTATUS;
        return;
    }
    while (len < 60u) tx_buf[len++] = 0;                /* shortest Ethernet frame */
    TXD->next = 0;
    TXD->buf = global(tx_buf);
    TXD->off_len = len;
    TXD->flags_len = F_SOP | F_EOP | F_OWNER | len;
    TXHDP(0) = (uint32_t)TXD;
    g_emac.tx++;
}
