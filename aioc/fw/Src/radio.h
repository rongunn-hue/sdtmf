#ifndef RADIO_H
#define RADIO_H
#include <stdint.h>
void radio_init(void);        /* USART1: PA9 TX -> radio (K1 3.5 mm sleeve, shared with PTT), PA10 RX <- radio (2.5 mm ring); 38400 8N1 until the host sets another rate */
void radio_task(void);        /* second USB serial port <-> radio, transparent */
int  radio_tx_busy(void);     /* serial transmitter active: PTT must not be asserted */
uint32_t radio_stat(int i);   /* 0 host->radio bytes, 1 radio->host bytes, 2 host bytes dropped (PTT on), 3 uart errors */
int  radio_rssi_request(void);   /* read-only RSSI query (0x0527) sent to the radio; 0 = queued, -1 = refused (PTT on / ring full) */
int  radio_rssi_get(uint16_t *rssi, uint8_t *noise, uint8_t *glitch);   /* 1 once when a reply arrived since the request. (0,127,255) = radio has no measurement */
typedef struct { uint32_t sysclk, pclk2, cr1, cr2, cr3, brr, isr, cfgr3, moder, pupdr, afrh, rxne_irq_pending; } radio_regs_t;
void radio_regs_now(radio_regs_t *r);               /* current USART1 / RCC / GPIO settings (diagnostics, command W) */
const radio_regs_t *radio_regs_boot(int which);       /* 0 = taken at the end of radio_init, 1 = taken ~1.5 s after boot (before any host opens the port) */
#endif
