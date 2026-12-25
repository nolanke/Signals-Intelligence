/* Small IPv4 responder: ARP, ping and UDP. Portable C89, no hardware access.
   Each frame in gives at most one frame out. No fragments, no TCP yet. */
#ifndef NET_H
#define NET_H
#include <stdint.h>
#define NET_FRAME_MAX 1514u

typedef struct {
    uint8_t mac[6], ip[4];
    uint32_t port;
    /* Handles one datagram; writes the answer to out, returns its length. */
    uint32_t (*udp)(const uint8_t *data, uint32_t len, uint8_t *out);
} net_t;

/* Returns the length of the answer in tx, or 0. rx and tx must not overlap. */
uint32_t net_input(const net_t *n, const uint8_t *rx, uint32_t len, uint8_t *tx);
#endif
