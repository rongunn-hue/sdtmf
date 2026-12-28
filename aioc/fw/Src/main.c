/* SDTMF modem firmware for the AIOC hardware. Start-up, clock and DFU-reboot code adapted from the AIOC firmware (skuep/AIOC, MIT licence, Src/main.c). */
#include "stm32f3xx_hal.h"
#include "tusb.h"
#include "audio.h"
#include "ptt.h"
#include "modem.h"
#include "led.h"
#include "radio.h"

#define SYSTEM_MEMORY_BASE 0x1FFFD800u          /* ST ROM bootloader, STM32F302xB/C (AN2606) */
#define USB_RESET_DELAY 100

uint32_t ram_probe_result[5];
extern void modem_paint_stack(void);
static IWDG_HandleTypeDef iwdg = { .Instance = IWDG, .Init = { .Prescaler = IWDG_PRESCALER_8, .Reload = 0x02FF, .Window = 0x0FFF } };

static void clock_config(void)
{
    RCC_OscInitTypeDef osc = { .OscillatorType = RCC_OSCILLATORTYPE_HSE, .HSEState = RCC_HSE_ON, .HSEPredivValue = RCC_HSE_PREDIV_DIV1,
        .PLL = { .PLLState = RCC_PLL_ON, .PLLSource = RCC_CFGR_PLLSRC_HSE_PREDIV, .PLLMUL = RCC_PLL_MUL9 } };           /* 8 MHz * 9 = 72 MHz */
    HAL_RCC_OscConfig(&osc);
    RCC_PeriphCLKInitTypeDef pc = { .PeriphClockSelection = RCC_PERIPHCLK_USB, .USBClockSelection = RCC_USBCLKSOURCE_PLL_DIV1_5 };   /* 48 MHz USB */
    HAL_RCCEx_PeriphCLKConfig(&pc);
    RCC_ClkInitTypeDef ck = { .ClockType = RCC_CLOCKTYPE_SYSCLK | RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2,
        .SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK, .AHBCLKDivider = RCC_SYSCLK_DIV1, .APB1CLKDivider = RCC_HCLK_DIV2, .APB2CLKDivider = RCC_HCLK_DIV1 };
    HAL_RCC_ClockConfig(&ck, FLASH_LATENCY_2);
    NVIC_SetPriority(SysTick_IRQn, 6);
}

#ifdef FW_DIAG
static void ram_probe(void)                      /* writes/reads above the 16 KB this build uses; bus faults are ignored while probing */
{
    static const uint32_t a[5] = { 0x20004000u, 0x20006000u, 0x20008000u, 0x2000A000u, 0x10000000u };
    SCB->CCR |= SCB_CCR_BFHFNMIGN_Msk; __set_FAULTMASK(1);
    for (int i = 0; i < 5; i++) {
        volatile uint32_t *p = (volatile uint32_t *)a[i]; uint32_t ok = 0;
        *p = 0x5A5AA5A5u; __DSB(); if (*p == 0x5A5AA5A5u) { *p = 0xA5A55A5Au; __DSB(); ok = (*p == 0xA5A55A5Au); }
        ram_probe_result[i] = ok;
    }
    __set_FAULTMASK(0); SCB->CCR &= ~SCB_CCR_BFHFNMIGN_Msk;
}
#endif

static void system_reset(void)
{
    uint32_t flags = RCC->CSR;
    RCC->CSR |= RCC_CSR_RMVF;
    if (!(flags & RCC_CSR_PORRSTF)) {            /* the USB pull-up is hard-wired: force a re-enumeration after any reset except power-on */
        __HAL_RCC_GPIOA_CLK_ENABLE();
        GPIO_InitTypeDef g = { .Pin = GPIO_PIN_12, .Mode = GPIO_MODE_OUTPUT_PP, .Pull = GPIO_PULLDOWN, .Speed = GPIO_SPEED_FREQ_LOW };
        HAL_GPIO_Init(GPIOA, &g); GPIOA->BRR = GPIO_PIN_12;
        SysTick->LOAD = ((uint32_t)USB_RESET_DELAY * (HAL_RCC_GetHCLKFreq() / 1000)) - 1;
        SysTick->CTRL = SysTick_CTRL_CLKSOURCE_Msk | SysTick_CTRL_ENABLE_Msk;
        while (!(SysTick->CTRL & SysTick_CTRL_COUNTFLAG_Msk)) { }
        SysTick->CTRL = 0;
    }
    if (flags & RCC_CSR_WWDGRSTF) {              /* reset by the DFU-detach watchdog: jump into the ST bootloader */
        asm volatile ("msr msp, %[sp]\n bx %[pc]\n" :: [sp] "r" (*(uint32_t *)SYSTEM_MEMORY_BASE), [pc] "r" (*(uint32_t *)(SYSTEM_MEMORY_BASE + 4)));
    }
    HAL_Init();
    __HAL_RCC_SYSCFG_CLK_ENABLE();
}

void app_service(void) { tud_task(); HAL_IWDG_Refresh(&iwdg); }

int main(void)
{
    system_reset();
    ptt_init();                                  /* PTT pins low before anything else */
    led_init();
    clock_config();
#ifdef FW_DIAG
    ram_probe();
#endif
    modem_paint_stack();
    __HAL_REMAPINTERRUPT_USB_ENABLE();
    __HAL_RCC_USB_CLK_ENABLE();
    __HAL_RCC_GPIOA_CLK_ENABLE();
    GPIO_InitTypeDef usb = { .Pin = GPIO_PIN_11 | GPIO_PIN_12, .Mode = GPIO_MODE_AF_PP, .Pull = GPIO_NOPULL, .Speed = GPIO_SPEED_FREQ_HIGH, .Alternate = GPIO_AF14_USB };
    HAL_GPIO_Init(GPIOA, &usb);
#ifndef FW_DIAG
    audio_init();
    modem_init();
    radio_init();
#endif
    tud_init(BOARD_TUD_RHPORT);
    NVIC_SetPriority(USB_LP_IRQn, 4); NVIC_SetPriority(USB_HP_IRQn, 4);
    HAL_IWDG_Init(&iwdg);
    for (;;) { app_service(); modem_task();
#ifndef FW_DIAG
        radio_task();
#endif
    }
}

void USB_HP_IRQHandler(void) { tud_int_handler(0); }
void USB_LP_IRQHandler(void) { tud_int_handler(0); }
void USBWakeUp_RMP_IRQHandler(void) { tud_int_handler(0); }
void tud_mount_cb(void) { }
void tud_umount_cb(void) { ptt_off(); }                 /* host gone or unplugged: PTT off */
void tud_suspend_cb(bool remote_wakeup_en) { (void)remote_wakeup_en; ptt_off(); }
void tud_resume_cb(void) { }
void SysTick_Handler(void) { HAL_IncTick(); led_tick(); }
void HardFault_Handler(void) { ptt_off(); for (;;) { } }     /* the watchdog resets us; PTT already low */
void NMI_Handler(void) { }
void MemManage_Handler(void) { HardFault_Handler(); }
void BusFault_Handler(void) { HardFault_Handler(); }
void UsageFault_Handler(void) { HardFault_Handler(); }
void SVC_Handler(void) { }
void DebugMon_Handler(void) { }
void PendSV_Handler(void) { }
