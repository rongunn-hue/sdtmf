#include "k5proto.h"
#include <string.h>

static const uint8_t KEY[16] = { 0x16, 0x6C, 0x14, 0xE6, 0x2E, 0x91, 0x0D, 0x40, 0x21, 0x35, 0xD5, 0x40, 0x13, 0x03, 0xE9, 0x80 };

uint16_t k5_crc16(const uint8_t *d, int n)
{
    uint16_t crc = 0;
    for (int i = 0; i < n; i++) {
        crc ^= (uint16_t)((uint16_t)d[i] << 8);
        for (int k = 0; k < 8; k++) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}

int k5_build(uint16_t id, const uint8_t *body, int blen, uint8_t *out)
{
    uint8_t pl[K5_MAX_PL + 2]; int n = 4 + blen;
    if (blen < 0 || n > K5_MAX_PL) return -1;
    pl[0] = (uint8_t)id; pl[1] = (uint8_t)(id >> 8); pl[2] = (uint8_t)blen; pl[3] = (uint8_t)(blen >> 8);
    if (blen) memcpy(pl + 4, body, (size_t)blen);
    uint16_t c = k5_crc16(pl, n); pl[n] = (uint8_t)c; pl[n + 1] = (uint8_t)(c >> 8);
    out[0] = 0xAB; out[1] = 0xCD; out[2] = (uint8_t)n; out[3] = (uint8_t)(n >> 8);
    for (int i = 0; i < n + 2; i++) out[4 + i] = pl[i] ^ KEY[i & 15];
    out[n + 6] = 0xDC; out[n + 7] = 0xBA;
    return n + 8;
}

/* A false start (AB CD inside noise) costs at most the one frame that follows within K5_MAX_PL bytes; the sniffer then restarts at the next AB. */
int k5_feed(k5_sniff_t *s, uint8_t c)
{
    if (s->n == 0) { if (c == 0xAB) s->buf[s->n++] = c; return 0; }
    if (s->n == 1) {
        if (c == 0xCD) s->buf[s->n++] = c; else { s->n = 0; if (c == 0xAB) s->buf[s->n++] = c; }
        return 0;
    }
    s->buf[s->n++] = c;
    if (s->n < 4) return 0;
    int len = s->buf[2] | (s->buf[3] << 8);
    if (len < 4 || len > K5_MAX_PL) { s->n = 0; if (c == 0xAB) s->buf[s->n++] = c; return 0; }
    int total = len + 8;
    if (s->n < total) return 0;
    s->n = 0;
    if (s->buf[total - 2] != 0xDC || s->buf[total - 1] != 0xBA) { if (c == 0xAB) s->buf[s->n++] = c; return 0; }
    uint8_t pl[K5_MAX_PL];
    for (int i = 0; i < len; i++) pl[i] = s->buf[4 + i] ^ KEY[i & 15];
    int inner = pl[2] | (pl[3] << 8);
    if (inner > len - 4) inner = len - 4;
    memcpy(s->body, pl + 4, (size_t)inner); s->blen = inner;
    return pl[0] | (pl[1] << 8);
}
