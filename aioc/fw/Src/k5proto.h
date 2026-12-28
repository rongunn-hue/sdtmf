#ifndef K5PROTO_H
#define K5PROTO_H
#include <stdint.h>
/* UV-K5 (Dock/EGZUMER0 firmware) serial protocol pieces needed on the AIOC: build a request, sniff replies. Facts from app/uart.c:
 * frame = AB CD | len u16 | payload | DC BA; PC->radio payload+CRC16/XMODEM is XORed with a 16-byte key, radio->PC frames carry
 * two pad bytes instead of a CRC (so a reply is len+8 bytes long). */
#define K5_RSSI_REQ 0x0527
#define K5_RSSI_REP 0x0528
uint16_t k5_crc16(const uint8_t *d, int n);
int      k5_build(uint16_t id, const uint8_t *body, int blen, uint8_t *out);      /* returns frame length (blen + 12) */

#define K5_MAX_PL 160
typedef struct { uint8_t buf[K5_MAX_PL + 8]; int n; uint8_t body[K5_MAX_PL]; int blen; } k5_sniff_t;
int k5_feed(k5_sniff_t *s, uint8_t c);        /* feed one radio->PC byte; returns the command id when a complete valid frame ended here (body in s->body, s->blen), else 0 */
#endif
