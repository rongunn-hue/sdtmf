/* Offline decoder for a recorded capture: reads raw signed 16-bit mono samples at 48 kHz from a file and prints every frame the same decoder finds.
 * gcc -O2 -DSDTMF_SMALL -Isrc/sdtmf tools/decode_raw.c src/sdtmf/sdtmf.c -lm -o decode_raw     usage: ./decode_raw capture48k.raw [baud] [comp] */
#include "sdtmf.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: %s file.raw [baud] [comp]\n", argv[0]); return 2; }
    int baud = argc > 2 ? atoi(argv[2]) : 300, comp = argc > 3 ? atoi(argv[3]) : 1;
    FILE *f = fopen(argv[1], "rb"); if (!f) { perror("open"); return 2; }
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    int16_t *x = malloc((size_t)sz); if (fread(x, 1, (size_t)sz, f) != (size_t)sz) return 2; fclose(f);
    int n = (int)(sz / 2); sdtmf_rs_init();
    static sdtmf_stream_t S; sdtmf_stream_init(&S, baud, comp);
    int found = 0, at = 0;
    while (at < n) {
        sdtmf_rx_t rx; int used = 0;
        if (sdtmf_stream_push_s16(&S, x + at, n - at, &rx, &used)) { found++; printf("DECODED at %.3f s: seq=%u fixed=%d lane=%d: %s\n", (at + used) / 48000.0, rx.seq, rx.corrected, rx.offset, rx.text); }
        if (used <= 0) break; at += used;
    }
    printf("%d frame(s) in %.2f s\n", found, n / 48000.0); return 0;
}
