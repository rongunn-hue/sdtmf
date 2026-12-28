/* Status LED: two LEDs wired anti-parallel between PB8 and PB9 (as in the stock AIOC firmware).
 *   PB9 high / PB8 low = LED0 (the stock "power/idle" LED, assumed green)   PB8 high / PB9 low = LED1 (the stock PTT1 LED, assumed red)
 * Green: dim heartbeat (5%), solid for 150 ms after each received frame. Red: solid while PTT is on (priority over green).
 * Which colour is which has not been checked by eye. */
#include "led.h"
#include "ptt.h"
#include "stm32f3xx_hal.h"

static volatile uint32_t rx_until;
void led_init(void)
{
    __HAL_RCC_GPIOB_CLK_ENABLE();
    GPIOB->BRR = GPIO_PIN_8 | GPIO_PIN_9;
    GPIO_InitTypeDef g = { .Pin = GPIO_PIN_8 | GPIO_PIN_9, .Mode = GPIO_MODE_OUTPUT_PP, .Pull = GPIO_NOPULL, .Speed = GPIO_SPEED_FREQ_LOW };
    HAL_GPIO_Init(GPIOB, &g);
}
void led_rx_flash(void) { rx_until = HAL_GetTick() + 150u; }
void led_tick(void)
{
    uint32_t t = HAL_GetTick();
    if (ptt_is_on()) { GPIOB->BSRR = GPIO_PIN_8 | (GPIO_PIN_9 << 16); return; }                                  /* red */
    if ((int32_t)(rx_until - t) > 0 || (t % 20u) == 0u) { GPIOB->BSRR = GPIO_PIN_9 | (GPIO_PIN_8 << 16); return; }  /* green */
    GPIOB->BRR = GPIO_PIN_8 | GPIO_PIN_9;
}
