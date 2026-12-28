#ifndef MODEM_H
#define MODEM_H
void modem_init(void);
void modem_task(void);      /* call from the main loop: serial commands, receive, transmit state machine */
void app_service(void);     /* tud_task + watchdog; the modem calls it inside long operations */
#endif
