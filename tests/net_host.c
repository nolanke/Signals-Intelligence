/* PC stand-in for the board's Ethernet port: frames come on stdin and answers
   go to stdout, each with a 4-byte length in front (0 = no answer). */
#include <stdio.h>
#include "net.h"
#include "netapp.h"
#include "packet.h"
#include "rxlink.h"
#include "platform.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static const net_t k_net = {
    { 0x00, 0x24, 0xBA, 0x7A, 0x85, 0xE0 }, { 192, 168, 2, 100 }, APP_PORT, app_udp
};

/* One program does the work of all cores here. */
uint32_t cycles_now(void) { return 0; }
void *core_addr(void *p, int core) { (void)core; return p; }

int main(void)
{
    static uint8_t rx[2048], tx[2048];
    uint32_t n;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    ft_init();
    cr_init();
    tn_init();
    mk_init();
    sb_init();
    qp_init();
    wx_init();
    app_init();
    while (fread(&n, 4, 1, stdin) == 1 && n <= sizeof rx && fread(rx, 1, n, stdin) == n) {
        n = net_input(&k_net, rx, n, tx);
        while (pk_poll() || ft_poll() || cr_poll() || tn_poll() || mk_poll() || sb_poll() || qp_poll() || wx_poll()) { }
        fwrite(&n, 4, 1, stdout);
        fwrite(tx, 1, n, stdout);
        fflush(stdout);
    }
    return 0;
}
