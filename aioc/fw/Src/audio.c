/* ADC / DAC / timers for the AIOC hardware, adapted from the AIOC firmware (skuep/AIOC, MIT licence, Src/usb_audio.c).
 * RX: TIM3 TRGO triggers ADC2 channel 12 (PB2) at 48 kHz, 12 bit left aligned, EOS interrupt stores a signed 16-bit sample.
 *     With the default gain 1x the bias comes from OPAMP2 (follower, 50% VDDA) as in the stock firmware.
 * TX: TIM6 TRGO transfers DAC1 DHR to the output (PA4); its update interrupt loads the next sample (silence = mid scale when the ring is empty).
 * PA3 is pulled low = normal (non-boosted) microphone level, as in the stock default. */
#include "audio.h"
#include "ptt.h"
#include "stm32f3xx_hal.h"

#define FS 48000u
static int16_t rxbuf[RX_RING], txbuf[TX_RING];
static volatile uint32_t rxh, rxt, txh, txt, rxover, txunder, txact;

static void gpio_init(void)
{
    __HAL_RCC_GPIOA_CLK_ENABLE(); __HAL_RCC_GPIOB_CLK_ENABLE();
    GPIO_InitTypeDef g = { .Mode = GPIO_MODE_ANALOG, .Pull = GPIO_NOPULL, .Speed = GPIO_SPEED_FREQ_LOW };
    g.Pin = GPIO_PIN_2; HAL_GPIO_Init(GPIOB, &g);                       /* ADC2 in12 */
    g.Pin = GPIO_PIN_5 | GPIO_PIN_6 | GPIO_PIN_4; HAL_GPIO_Init(GPIOA, &g);   /* OPAMP1 in, OPAMP2 out, DAC1 out */
    g.Pin = GPIO_PIN_3; g.Mode = GPIO_MODE_OUTPUT_OD; HAL_GPIO_Init(GPIOA, &g); GPIOA->BRR = GPIO_PIN_3;   /* ATTEN low */
}
static uint32_t timer_div(uint32_t hz)
{
    uint32_t tf = (HAL_RCC_GetHCLKFreq() == HAL_RCC_GetPCLK1Freq()) ? HAL_RCC_GetPCLK1Freq() : 2 * HAL_RCC_GetPCLK1Freq();
    return (tf + hz / 2) / hz;
}
static void adc_init(void)
{
    __HAL_RCC_ADC1_CLK_ENABLE(); __HAL_RCC_ADC2_CLK_ENABLE();
    ADC1->CR = 0; ADC2->CR = 0; ADC1->CR = 1u << ADC_CR_ADVREGEN_Pos; ADC2->CR = 1u << ADC_CR_ADVREGEN_Pos;
    for (volatile int i = 0; i < 2000; i++) { }
    ADC12_COMMON->CCR = (0x1 << ADC12_CCR_CKMODE_Pos) | (0x00 << ADC12_CCR_MULTI_Pos);
    ADC1->CR |= ADC_CR_ADCAL; ADC2->CR |= ADC_CR_ADCAL;
    while ((ADC1->CR & ADC_CR_ADCAL) || (ADC2->CR & ADC_CR_ADCAL)) { }
    ADC1->CR |= ADC_CR_ADEN; ADC2->CR |= ADC_CR_ADEN;
    while (!(ADC1->ISR & ADC_ISR_ADRDY) || !(ADC2->ISR & ADC_ISR_ADRDY)) { }
    ADC1->CFGR = (0x01 << ADC_CFGR_EXTEN_Pos) | (0x04 << ADC_CFGR_EXTSEL_Pos) | ADC_CFGR_ALIGN | (0x00 << ADC_CFGR_RES_Pos);   /* TIM3_TRGO, left aligned, 12 bit */
    ADC2->CFGR = ADC1->CFGR;
    ADC1->SMPR1 = 0x7 << ADC_SMPR1_SMP3_Pos;  ADC2->SMPR2 = 0x7 << ADC_SMPR2_SMP12_Pos;     /* 601.5 cycles */
    ADC1->SQR1 = (3 << ADC_SQR1_SQ1_Pos) | (0 << ADC_SQR1_L_Pos);  ADC2->SQR1 = (12 << ADC_SQR1_SQ1_Pos) | (0 << ADC_SQR1_L_Pos);
    ADC1->IER = ADC_IER_EOSIE; ADC2->IER = ADC_IER_EOSIE;
    NVIC_SetPriority(ADC1_2_IRQn, 2);
}
static void rx_config_1x(void)
{
    OPAMP1->CSR = 0; OPAMP2->CSR = 0;
    OPAMP2->CSR = OPAMP_FOLLOWER_MODE | OPAMP_VREF_50VDDA | OPAMP_CSR_FORCEVP | OPAMP2_CSR_OPAMP2EN;      /* 50% VDD bias */
    if (!(ADC2->CR & ADC_CR_ADSTART)) ADC2->CR |= ADC_CR_ADSTART;       /* ADC2, direct input */
}
void audio_init(void)
{
    gpio_init();
    __HAL_RCC_TIM3_CLK_ENABLE(); __HAL_RCC_TIM6_CLK_ENABLE(); __HAL_RCC_DAC1_CLK_ENABLE();
    uint32_t d = timer_div(FS);
    TIM3->CR1 = TIM_AUTORELOAD_PRELOAD_ENABLE; TIM3->CR2 = TIM_TRGO_UPDATE; TIM3->PSC = 0; TIM3->ARR = d - 1; TIM3->EGR = TIM_EGR_UG;
    TIM6->CR1 = TIM_AUTORELOAD_PRELOAD_ENABLE; TIM6->CR2 = TIM_TRGO_UPDATE; TIM6->PSC = 0; TIM6->ARR = d - 1; TIM6->EGR = TIM_EGR_UG;
    adc_init();
    DAC->CR = (0x0 << DAC_CR_TSEL1_Pos) | DAC_CR_TEN1 | DAC_CR_EN1;      /* TIM6 TRGO */
    DAC1->DHR12L1 = 32768;
    rx_config_1x();
    TIM6->SR = 0; TIM6->DIER = TIM_DIER_UIE;
    NVIC_SetPriority(TIM6_DAC1_IRQn, 2); NVIC_EnableIRQ(TIM6_DAC1_IRQn);
    NVIC_EnableIRQ(ADC1_2_IRQn);
    TIM6->CR1 |= TIM_CR1_CEN; TIM3->CR1 |= TIM_CR1_CEN;
}

void ADC1_2_IRQHandler(void)
{
    uint32_t v;
    if (ADC2->ISR & ADC_ISR_EOS) { ADC2->ISR = ADC_ISR_EOS; v = ADC2->DR; }
    else if (ADC1->ISR & ADC_ISR_EOS) { ADC1->ISR = ADC_ISR_EOS; v = ADC1->DR; }
    else return;
    rxbuf[rxh & (RX_RING - 1)] = (int16_t)((int32_t)v - 32768);
    rxh++;
}
void TIM6_DAC_IRQHandler(void)
{
    if (!(TIM6->SR & TIM_SR_UIF)) return;
    TIM6->SR = (uint32_t)~TIM_SR_UIF;
    int16_t s = 0;
    if (txt != txh) { s = txbuf[txt & (TX_RING - 1)]; txt++; } else if (txact) txunder++;
    DAC1->DHR12L1 = (uint32_t)((int32_t)s + 32768) & 0xFFFFu;
    ptt_tick();
}

uint32_t audio_rx_avail(void) { return rxh - rxt; }
uint32_t audio_rx_read(int16_t *dst, uint32_t n)
{
    uint32_t av = rxh - rxt;
    if (av > RX_RING) { rxover++; rxt = rxh - RX_RING / 2; av = RX_RING / 2; }      /* fell behind: drop the oldest half */
    if (n > av) n = av;
    for (uint32_t i = 0; i < n; i++) dst[i] = rxbuf[(rxt + i) & (RX_RING - 1)];
    rxt += n;
    return n;
}
uint32_t audio_rx_overruns(void) { return rxover; }
uint32_t audio_tx_space(void) { return TX_RING - (txh - txt); }
void audio_tx_write(const int16_t *src, uint32_t n) { for (uint32_t i = 0; i < n; i++) txbuf[(txh + i) & (TX_RING - 1)] = src[i]; txh += n; }
uint32_t audio_tx_underruns(void) { return txunder; }
void audio_tx_active(int on) { txact = (uint32_t)on; }
