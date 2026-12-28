/* Round trip: every line of stdin (an addressed frame text) -> sdtmf_frame -> tone samples -> sdtmf_rx_buffer -> compare. Host only. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "sdtmf.h"
int main(void)
{
    static float x[48000 * 8]; uint8_t sym[SDTMF_MAX_SYMS]; char line[512]; int ok = 0, bad = 0, seq = 0;
    sdtmf_rs_init();
    while (fgets(line, sizeof line, stdin)) {
        int n = (int)strcspn(line, "\r\n"); line[n] = 0; if (!n) continue;
        int ns = sdtmf_frame(line, n, (uint8_t)seq++, 0, 2, sym);
        sdtmf_tx_t tx; sdtmf_tx_start(&tx, sym, ns, 300);
        memset(x, 0, sizeof x); int pad = 2400, got = sdtmf_tx_samples(&tx, x + pad, 48000 * 7);
        sdtmf_rx_t r; int d = sdtmf_rx_buffer(x, pad + got + pad, 300, 1, &r);
        if (d && r.n == n && !memcmp(r.text, line, n)) ok++; else { bad++; printf("FAIL (%d chars): %s\n", n, line); }
    }
    printf("round trip: %d ok, %d failed\n", ok, bad); return bad != 0;
}
