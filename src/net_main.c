/* Core 1 runs the packet decoder (packet.h), started first by run_net.js.
   Ethernet service on core 0: 192.168.2.100, UDP port 6472 (see netapp.h).
   Prints nothing: TI's printf and its heap took 24 KB. debug/run_net.js reads g_done: 1 = running,
   3 = not a C6472, 10 + n = emac_init() returned n. */
#include "emac.h"
#include "net.h"
#include "netapp.h"
#include "packet.h"
#include "platform.h"

/* The address the factory demo uses on this board, read from its ARP reply. */
static const net_t k_net = {
    { 0x00, 0x24, 0xBA, 0x7A, 0x85, 0xE0 }, { 192, 168, 2, 100 }, APP_PORT, app_udp
};
platform_info_t g_info;
volatile uint32_t g_done;
volatile uint32_t g_link;                       /* emac_link() at the start */

int main(void)
{
    uint32_t len, t, frac = 0;
    const uint8_t *f;
    int r;

    if (!platform_init(&g_info)) { g_done = 3; return 3; }
    if (g_info.core == 1) {
        pk_init();
        g_done = 1;
        for (;;) pk_poll();
    }
    if (g_info.core != 0) { g_done = 1; return 0; }
    app_init();
    r = emac_init(k_net.mac);
    if (r) {
        g_done = 10u + (uint32_t)r;
        return r;
    }
    g_link = emac_link();
    g_done = 1;
    for (;;) {
        f = emac_poll(&len);
        if (!f) continue;
        t = cycles_now();
        g_app_ext[1] = g_emac.rx;
        g_app_ext[2] = g_emac.rx_bad;
        g_app_ext[3] = g_emac.rx_restart;
        len = net_input(&k_net, f, len, emac_tx_buf());
        emac_release();
        if (len) emac_send(len);
        frac += cycles_now() - t;
        g_app_ext[0] += frac >> 10;
        frac &= 1023u;
    }
}
