/* See net.h. RFC 826 (ARP), 791 (IP), 792 (ICMP), 768 (UDP), 1071 (checksum). */
#include "net.h"

static uint32_t get16(const uint8_t *p) { return ((uint32_t)p[0] << 8) | p[1]; }
static void put16(uint8_t *p, uint32_t v) { p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)v; }

static void copy(uint8_t *d, const uint8_t *s, uint32_t n) { while (n--) *d++ = *s++; }

static int same(const uint8_t *a, const uint8_t *b, uint32_t n)
{
    while (n--) if (*a++ != *b++) return 0;
    return 1;
}

static uint32_t sum16(uint32_t s, const uint8_t *p, uint32_t n)
{
    uint32_t i;
    for (i = 0; i + 1 < n; i += 2) s += get16(p + i);
    if (n & 1u) s += (uint32_t)p[n - 1] << 8;
    while (s >> 16) s = (s & 0xFFFFu) + (s >> 16);
    return s;
}

static uint32_t arp(const net_t *n, const uint8_t *rx, uint32_t len, uint8_t *tx)
{
    static const uint8_t head[8] = { 0, 1, 8, 0, 6, 4, 0, 1 };   /* Ethernet, IPv4, request */
    if (len < 42 || !same(rx + 14, head, 8) || !same(rx + 38, n->ip, 4)) return 0;
    copy(tx, rx + 22, 6);
    copy(tx + 6, n->mac, 6);
    put16(tx + 12, 0x0806u);
    copy(tx + 14, head, 8);
    tx[21] = 2;                                                  /* reply */
    copy(tx + 22, n->mac, 6);
    copy(tx + 28, n->ip, 4);
    copy(tx + 32, rx + 22, 10);
    return 42;
}

/* Ethernet and IP headers for an answer with `body` bytes after them. */
static uint32_t ip_reply(const net_t *n, const uint8_t *rx, uint8_t *tx, uint32_t proto, uint32_t body)
{
    uint8_t *ip = tx + 14;
    copy(tx, rx + 6, 6);
    copy(tx + 6, n->mac, 6);
    put16(tx + 12, 0x0800u);
    ip[0] = 0x45; ip[1] = 0;
    put16(ip + 2, 20 + body);
    put16(ip + 4, 0);
    put16(ip + 6, 0x4000u);                                      /* do not fragment */
    ip[8] = 64; ip[9] = (uint8_t)proto;
    put16(ip + 10, 0);
    copy(ip + 12, n->ip, 4);
    copy(ip + 16, rx + 26, 4);
    put16(ip + 10, ~sum16(0, ip, 20));
    return 34 + body;
}

uint32_t net_input(const net_t *n, const uint8_t *rx, uint32_t len, uint8_t *tx)
{
    const uint8_t *ip = rx + 14, *p;
    uint32_t hl, total, body, s;

    if (len < 34) return 0;
    if (get16(rx + 12) == 0x0806u) return arp(n, rx, len, tx);
    if (get16(rx + 12) != 0x0800u || (ip[0] >> 4) != 4) return 0;
    hl = 4u * (ip[0] & 15u);
    total = get16(ip + 2);
    if (hl < 20 || total < hl + 8 || total > len - 14 || total > NET_FRAME_MAX - 14) return 0;
    if (sum16(0, ip, hl) != 0xFFFFu) return 0;
    if (get16(ip + 6) & 0x3FFFu) return 0;                       /* a fragment */
    if (!same(ip + 16, n->ip, 4) || (rx[0] & 1)) return 0;       /* unicast to us only */
    p = ip + hl;
    body = total - hl;

    if (ip[9] == 1) {                                            /* ICMP */
        if (p[0] != 8 || p[1] != 0 || sum16(0, p, body) != 0xFFFFu) return 0;
        copy(tx + 34, p, body);
        tx[34] = 0;
        put16(tx + 36, 0);
        put16(tx + 36, ~sum16(0, tx + 34, body));
        return ip_reply(n, rx, tx, 1, body);
    }
    if (ip[9] == 17) {                                           /* UDP */
        uint32_t ulen = get16(p + 4), out;
        if (get16(p + 2) != n->port || ulen < 8 || ulen > body) return 0;
        if (get16(p + 6)) {
            s = sum16(17u + ulen, ip + 12, 8);
            if (sum16(s, p, ulen) != 0xFFFFu) return 0;
        }
        out = n->udp(p + 8, ulen - 8, tx + 42);
        if (!out) return 0;
        copy(tx + 34, p + 2, 2);
        copy(tx + 36, p, 2);
        put16(tx + 38, out + 8);
        put16(tx + 40, 0);
        ip_reply(n, rx, tx, 17, out + 8);
        s = ~sum16(sum16(17u + out + 8, tx + 26, 8), tx + 34, out + 8) & 0xFFFFu;
        put16(tx + 40, s ? s : 0xFFFFu);
        return 42 + out;
    }
    return 0;
}
