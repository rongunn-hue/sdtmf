#ifndef AUDIO_H
#define AUDIO_H
#include <stdint.h>
#define RX_RING 2048u               /* 42.7 ms at 48 kHz, power of 2 */
#define TX_RING 1024u
void audio_init(void);              /* ADC2 (PB2/ch12) <- TIM3 @48 kHz, DAC1 (PA4) <- TIM6 @48 kHz; both interrupt driven */
uint32_t audio_rx_avail(void);      /* samples waiting */
uint32_t audio_rx_read(int16_t *dst, uint32_t n);
uint32_t audio_rx_overruns(void);   /* times the reader fell a whole ring behind */
uint32_t audio_tx_space(void);
void audio_tx_write(const int16_t *src, uint32_t n);
uint32_t audio_tx_underruns(void);  /* DAC wanted a sample while a transmission was active and the ring was empty */
void audio_tx_active(int on);       /* count underruns only while a frame is being sent */
#endif
