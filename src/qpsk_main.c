/* Core 5's program: 3600 bit/s packet (qpsk.c) and WSPR (wsprx.c). debug/run_net.js loads it. No printf: nothing
   is connected. g_done: 1 = running, 3 = not a C6472 or not core 5. */
#include "rxlink.h"
#include "platform.h"

platform_info_t g_info;
volatile uint32_t g_done;

int main(void)
{
    if (!platform_init(&g_info) || g_info.core != 5) { g_done = 3; return 3; }
    qp_init();
    wx_init();
    g_done = 1;
    for (;;) if (!qp_poll()) wx_poll();
}
