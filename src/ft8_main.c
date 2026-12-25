/* Core 2's program: FT8 (ft8.c). debug/run_net.js loads it. No printf: nothing
   is connected. g_done: 1 = running, 3 = not a C6472 or not core 2. */
#include "rxlink.h"
#include "platform.h"

platform_info_t g_info;
volatile uint32_t g_done;

int main(void)
{
    if (!platform_init(&g_info) || g_info.core != 2) { g_done = 3; return 3; }
    ft_init();
    g_done = 1;
    for (;;) {
        /* The PC looks 4 times a second and core 0 keeps 32 messages: 10 ms apart. */
        if (ft_poll() == 2) {
            uint32_t t = cycles_now();
            while (cycles_now() - t < 6250000u) { }
        }
    }
}
