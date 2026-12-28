/* PTT: PA1 = PTT1 (K1 3.5 mm sleeve, through the NPN on the AIOC board), PA0 = PTT2 (3.5 mm tip; never driven here).
 * Safety: pins start LOW; unless built with -DAIOC_ALLOW_TX the PTT can never be asserted; with it, a hardware-timed limit drops PTT after PTT_MAX_SECONDS. */
#include "ptt.h"
#include "stm32f3xx_hal.h"
#include "radio.h"

static volatile int on;
static volatile uint32_t budget;

void ptt_init(void)
{
    __HAL_RCC_GPIOA_CLK_ENABLE();
    GPIOA->BRR = GPIO_PIN_0 | GPIO_PIN_1;
    GPIO_InitTypeDef g = { .Pin = GPIO_PIN_0 | GPIO_PIN_1, .Mode = GPIO_MODE_OUTPUT_PP, .Pull = GPIO_PULLDOWN, .Speed = GPIO_SPEED_FREQ_LOW };
    HAL_GPIO_Init(GPIOA, &g);
    on = 0;
}
void ptt_off(void) { GPIOA->BRR = GPIO_PIN_1; on = 0; }
void ptt_on(void)
{
#ifdef AIOC_ALLOW_TX
    if (radio_tx_busy()) return;                     /* the line is in use by the radio serial transmitter */
    budget = (uint32_t)PTT_MAX_SECONDS * 48000u; on = 1; GPIOA->BSRR = GPIO_PIN_1;
#endif
}
int ptt_is_on(void) { return on; }
void ptt_tick(void) { if (on && budget && --budget == 0) ptt_off(); }
