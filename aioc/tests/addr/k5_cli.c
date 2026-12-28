/* Host test driver for fw/Src/k5proto.c.  "build <id-hex> <body-hex|->" prints the frame hex; "sniff" reads hex bytes on stdin and prints "<id-hex> <body-hex>" per frame. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "../../fw/Src/k5proto.c"
static int hex(const char *s, uint8_t *o) { int n = 0; if (!strcmp(s, "-")) return 0; for (; s[0] && s[1]; s += 2) { char t[3] = { s[0], s[1], 0 }; o[n++] = (uint8_t)strtol(t, 0, 16); } return n; }
int main(int argc, char **argv)
{
    if (argc == 4 && !strcmp(argv[1], "build")) {
        uint8_t b[200], f[260]; int bl = hex(argv[3], b), n = k5_build((uint16_t)strtol(argv[2], 0, 16), b, bl, f);
        for (int i = 0; i < n; i++) printf("%02x", f[i]);
        printf("\n"); return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "sniff")) {
        static k5_sniff_t s; int c;
        char tok[8];
        while (scanf("%7s", tok) == 1) { c = (int)strtol(tok, 0, 16); int id = k5_feed(&s, (uint8_t)c); if (id) { printf("%04x ", id); for (int i = 0; i < s.blen; i++) printf("%02x", s.body[i]); printf("\n"); } }
        return 0;
    }
    return 2;
}
