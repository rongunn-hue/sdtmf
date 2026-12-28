#ifndef LED_H
#define LED_H
void led_init(void);
void led_tick(void);        /* 1 kHz, from SysTick */
void led_rx_flash(void);    /* a frame was received: green solid for 150 ms */
#endif
