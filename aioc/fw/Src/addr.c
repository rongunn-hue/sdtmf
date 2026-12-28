#include "addr.h"
#include <string.h>

static int is_up(char c) { return c >= 'A' && c <= 'Z'; }
static int is_dg(char c) { return c >= '0' && c <= '9'; }

/* regex ^[A-Z0-9]{1,2}[0-9][A-Z]{1,4}(-([0-9]|1[0-5]))?$ without backtracking surprises: try a 1- and a 2-character prefix */
static int call_with_prefix(const char *s, int p)
{
    for (int i = 0; i < p; i++) if (!(is_up(s[i]) || is_dg(s[i]))) return 0;
    if (!is_dg(s[p])) return 0;
    int k = 0; const char *q = s + p + 1;
    while (is_up(q[k])) k++;
    if (k < 1 || k > 4) return 0;
    q += k;
    if (*q == 0) return 1;
    if (*q != '-') return 0;
    q++;
    if (is_dg(q[0]) && q[1] == 0) return 1;                                   /* -0 .. -9 */
    if (q[0] == '1' && q[1] >= '0' && q[1] <= '5' && q[2] == 0) return 1;     /* -10 .. -15 */
    return 0;
}
int addr_valid_call(const char *s)
{
    if (strlen(s) > 11) return 0;
    return call_with_prefix(s, 1) || call_with_prefix(s, 2);
}
int addr_valid_dst(const char *s) { return !strcmp(s, "CQ") || !strcmp(s, "ALL") || addr_valid_call(s); }
void addr_upper(char *s) { for (; *s; s++) if (*s >= 'a' && *s <= 'z') *s = (char)(*s - 32); }

int addr_clean(char *b, int n)
{
    for (int i = 0; i < n; i++) {
        unsigned char c = (unsigned char)b[i];
        if (c == '\r' || c == '\n' || c == '\t') b[i] = ' ';
        else if (c < 32 || c > 126) return -1;
    }
    return n;
}

static int room(const char *dst, const char *src) { return ADDR_MAX_CHARS - ((int)strlen(dst) + 4 + (int)strlen(src) + 2); }

int addr_frame_count(const char *dst, const char *src, int body_len)
{
    int r = room(dst, src);
    if (r < 8) return -1;
    return body_len > 0 ? (body_len + r - 1) / r : 1;
}

int addr_make_ex(const char *dst, const char *src, const char *body, int body_len, int idx, char *out, int sign_last)
{
    int r = room(dst, src), cnt = addr_frame_count(dst, src, body_len);
    if (cnt < 0 || idx < 0 || idx >= cnt) return -1;
    int n = 0, a = idx * r, b = a + r < body_len ? a + r : body_len;
    size_t l;
    l = strlen(dst); memcpy(out + n, dst, l); n += (int)l;
    memcpy(out + n, " DE ", 4); n += 4;
    l = strlen(src); memcpy(out + n, src, l); n += (int)l;
    memcpy(out + n, ": ", 2); n += 2;
    if (b > a) { memcpy(out + n, body + a, (size_t)(b - a)); n += b - a; }
    if (sign_last && idx == cnt - 1 && n + 4 + (int)strlen(src) <= ADDR_MAX_CHARS) {  /* end-of-transmission signature */
        memcpy(out + n, " DE ", 4); n += 4;
        l = strlen(src); memcpy(out + n, src, l); n += (int)l;
    }
    out[n] = 0;
    return n;
}

int addr_make(const char *dst, const char *src, const char *body, int body_len, int idx, char *out)
{
    return addr_make_ex(dst, src, body, body_len, idx, out, 1);
}
