/* Core 3's program: CW (cwrx.c). debug/run_net.js loads it. No printf: nothing
   is connected. g_done: 1 = running, 3 = not a C6472 or not core 3. */
#include "rxlink.h"
#include "platform.h"

platform_info_t g_info;
volatile uint32_t g_done;

int main(void)
{
    if (!platform_init(&g_info) || g_info.core != 3) { g_done = 3; return 3; }
    cr_init();
    g_done = 1;
    for (;;) cr_poll();
}
