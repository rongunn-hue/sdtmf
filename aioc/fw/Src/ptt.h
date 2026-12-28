#ifndef PTT_H
#define PTT_H
#include <stdint.h>
void ptt_init(void);       /* both PTT pins become outputs, LOW (off). Always. */
void ptt_on(void);         /* only does something in the AIOC_ALLOW_TX build */
void ptt_off(void);
int  ptt_is_on(void);
void ptt_tick(void);       /* called once per DAC sample (48 kHz): hard on-time limit, independent of the main loop */
#define PTT_MAX_SECONDS 12
#endif
