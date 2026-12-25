/* Ethernet driver for the lower port (EMAC0). Polled, one receive and one
   transmit channel. */
#ifndef EMAC_H
#define EMAC_H
#include <stdint.h>
#define EMAC_BUF 1536           /* bytes per packet buffer */

/* 0 = ready, 1 = EMAC0 is not wired as RGMII, 2 = no power, 3 = old DMA did
   not stop, 4 = reset did not finish. */
int emac_init(const uint8_t mac[6]);
uint32_t emac_link(void);                       /* MDIO LINK: one bit per PHY */
/* Next good frame, or NULL. Call emac_release() when finished with it. */
const uint8_t *emac_poll(uint32_t *len);
void emac_release(void);
uint8_t *emac_tx_buf(void);                     /* waits until it is free */
void emac_send(uint32_t len);                   /* sends emac_tx_buf() */
typedef struct { uint32_t rx, rx_bad, rx_restart, tx, tx_timeout, macstatus; } emac_stats_t;
extern emac_stats_t g_emac;
#endif
