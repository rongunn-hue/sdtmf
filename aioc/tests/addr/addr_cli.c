/* Host test driver for fw/Src/addr.c: stdin lines "dst<TAB>src<TAB>body" -> prints "N" (frame count, or -1) then each frame on its own line. */
#include <stdio.h>
#include <string.h>
#include "../../fw/Src/addr.c"
int main(int argc, char **argv)
{
    int sign = !(argc > 1 && !strcmp(argv[1], "nosig"));
    static char line[2048], f[ADDR_MAX_CHARS + 8];
    while (fgets(line, sizeof line, stdin)) {
        line[strcspn(line, "\n")] = 0;
        char *d = line, *s = strchr(d, '\t'); if (!s) continue; *s++ = 0;
        char *b = strchr(s, '\t'); if (!b) continue; *b++ = 0;
        char dst[16], src[16]; strncpy(dst, d, 15); dst[15] = 0; strncpy(src, s, 15); src[15] = 0;
        addr_upper(dst); addr_upper(src);
        if (!addr_valid_dst(dst) || !addr_valid_call(src)) { puts("-1"); continue; }
        int n = (int)strlen(b);
        if (addr_clean(b, n) < 0) { puts("-1"); continue; }
        int cnt = addr_frame_count(dst, src, n);
        printf("%d\n", cnt);
        for (int i = 0; i < cnt; i++) { int l = addr_make_ex(dst, src, b, n, i, f, sign); if (l < 0) puts("ERR"); else puts(f); }
    }
    return 0;
}
