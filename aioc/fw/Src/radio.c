/* Radio serial link (CAT): the second USB serial port is a transparent pipe to the radio's UART, so radio serial tools work unchanged.
 * The radio's data input (K1 3.5 mm sleeve) is the same wire as PTT: the transmitter (TE) is switched on only while bytes are being sent, it is never
 * switched on while PTT is on (host bytes are dropped and counted), and PTT is refused while it is busy (ptt_on checks radio_tx_busy()).
 * DTR/RTS from the host are ignored on this port: they cannot key anything. Adapted from the approach of the AIOC firmware (skuep/AIOC, MIT, usb_serial.c). */
#include "radio.h"
#include "ptt.h"
#include "tusb.h"
#include "stm32f3xx_hal.h"
#include "k5proto.h"

#define RN 256u
static uint8_t rxr[RN], txr[RN];
static volatile uint32_t rxh, rxt, txh, txt, st_h2r, st_r2h, st_drop, st_err;

static k5_sniff_t sniff;
static volatile int rs_new; static uint16_t rs_rssi; static uint8_t rs_noise, rs_glitch;

static void enqueue(uint8_t c)       /* one byte into the UART transmit ring; caller checked there is room and PTT is off */
{
    txr[txh % RN] = c; txh++;
    __disable_irq();
    if (!(USART1->CR1 & USART_CR1_TE)) USART1->CR1 |= USART_CR1_TE | USART_CR1_TXEIE;
    else if (!(USART1->CR1 & (USART_CR1_TXEIE | USART_CR1_TCIE))) USART1->CR1 |= USART_CR1_TXEIE;
    __enable_irq();
}

/* Ask the radio for its RSSI (read-only request 0x0527). The reply is picked out of the radio->host stream by radio_task. Returns 0 if sent. */
int radio_rssi_request(void)
{
    uint8_t f[16]; int n = k5_build(K5_RSSI_REQ, 0, 0, f);
    if (n < 0 || ptt_is_on() || txh - txt + (uint32_t)n > RN) return -1;
    rs_new = 0;
    for (int i = 0; i < n; i++) enqueue(f[i]);
    st_h2r += (uint32_t)n;
    return 0;
}
int radio_rssi_get(uint16_t *rssi, uint8_t *noise, uint8_t *glitch)
{
    if (!rs_new) return 0;
    *rssi = rs_rssi; *noise = rs_noise; *glitch = rs_glitch; rs_new = 0;
    return 1;
}

static radio_regs_t snap[2];
void radio_regs_now(radio_regs_t *r)
{
    r->sysclk = HAL_RCC_GetSysClockFreq(); r->pclk2 = HAL_RCC_GetPCLK2Freq(); r->cr1 = USART1->CR1; r->cr2 = USART1->CR2; r->cr3 = USART1->CR3; r->brr = USART1->BRR;
    r->isr = USART1->ISR; r->cfgr3 = RCC->CFGR3; r->moder = GPIOA->MODER; r->pupdr = GPIOA->PUPDR; r->afrh = GPIOA->AFR[1]; r->rxne_irq_pending = NVIC_GetPendingIRQ(USART1_IRQn);
}
const radio_regs_t *radio_regs_boot(int which) { return &snap[which & 1]; }

void radio_init(void)
{
    __HAL_RCC_GPIOA_CLK_ENABLE(); __HAL_RCC_USART1_CLK_ENABLE();
    GPIO_InitTypeDef g = { .Pin = GPIO_PIN_9 | GPIO_PIN_10, .Mode = GPIO_MODE_AF_PP, .Pull = GPIO_PULLUP, .Speed = GPIO_SPEED_FREQ_HIGH, .Alternate = GPIO_AF7_USART1 };
    HAL_GPIO_Init(GPIOA, &g);
    USART1->CR1 = 0; USART1->CR2 = 0; USART1->CR3 = 0;
    USART1->BRR = (HAL_RCC_GetPCLK2Freq() + 19200u) / 38400u;
    USART1->CR1 = USART_CR1_UE | USART_CR1_RE | USART_CR1_RXNEIE;            /* receiver on, transmitter OFF */
    NVIC_SetPriority(USART1_IRQn, 3); NVIC_EnableIRQ(USART1_IRQn);
    radio_regs_now(&snap[0]);
}

void USART1_IRQHandler(void)
{
    uint32_t isr = USART1->ISR, cr1 = USART1->CR1;
    if (isr & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) { USART1->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NCF | USART_ICR_PECF; st_err++; }
    if (isr & USART_ISR_RXNE) { uint8_t c = (uint8_t)USART1->RDR; if (rxh - rxt < RN) { rxr[rxh % RN] = c; rxh++; } }
    if ((cr1 & USART_CR1_TXEIE) && (isr & USART_ISR_TXE)) {
        if (txt != txh) { USART1->TDR = txr[txt % RN]; txt++; }
        else USART1->CR1 = (USART1->CR1 & ~USART_CR1_TXEIE) | USART_CR1_TCIE;
    }
    if ((cr1 & USART_CR1_TCIE) && (isr & USART_ISR_TC)) {
        USART1->ICR = USART_ICR_TCCF;
        if (txt == txh) USART1->CR1 &= ~(USART_CR1_TE | USART_CR1_TCIE);       /* all sent: release the line */
        else USART1->CR1 = (USART1->CR1 & ~USART_CR1_TCIE) | USART_CR1_TXEIE;
    }
}

int radio_tx_busy(void) { return (USART1->CR1 & USART_CR1_TE) || txt != txh; }
uint32_t radio_stat(int i) { return i == 0 ? st_h2r : i == 1 ? st_r2h : i == 2 ? st_drop : st_err; }

void radio_task(void)
{
    static int rx_restarted;
    if (!rx_restarted && HAL_GetTick() > 1000 && !radio_tx_busy()) {        /* observed: until the host opened the port (which reconfigures USART1) no radio byte was ever received; restart the receiver once */
        rx_restarted = 1;
        radio_regs_now(&snap[1]);
    }
    /* host -> radio */
    while (tud_cdc_n_available(1)) {
        uint8_t c;
        if (ptt_is_on()) { tud_cdc_n_read(1, &c, 1); st_drop++; continue; }      /* the line is the PTT line right now */
        if (txh - txt >= RN) break;
        tud_cdc_n_read(1, &c, 1);
        enqueue(c); st_h2r++;
    }
    /* radio -> host */
    while (rxt != rxh) {
        uint8_t c = rxr[rxt % RN];
        if (tud_cdc_n_connected(1)) { if (!tud_cdc_n_write_available(1)) break; tud_cdc_n_write(1, &c, 1); }
        if (k5_feed(&sniff, c) == K5_RSSI_REP && sniff.blen >= 4) { rs_rssi = (uint16_t)(sniff.body[0] | (sniff.body[1] << 8)); rs_noise = sniff.body[2]; rs_glitch = sniff.body[3]; rs_new = 1; }
        rxt++; st_r2h++;
    }
    if (tud_cdc_n_connected(1)) tud_cdc_n_write_flush(1);
}

/* The radio port's baud rate follows the host ONLY while a program has the port open (DTR high). Found 2026-12-09 with the W command: the USB host sets a
 * default 9600 line coding at enumeration (before any program opens the port); applying that to USART1 made the radio's 38400 data garbage until a program
 * opened the port. When the port is closed the line goes back to 38400 8N1. Port 0 (modem commands) ignores all of this. */
static void uart_apply(uint32_t rate, uint8_t parity, uint8_t stop_bits)
{
    if (rate < 1200 || rate > 460800) return;
    uint32_t cr1 = USART1->CR1;
    USART1->CR1 = cr1 & ~USART_CR1_UE;
    USART1->BRR = (HAL_RCC_GetPCLK2Freq() + rate / 2) / rate;
    cr1 &= ~(USART_CR1_PCE | USART_CR1_PS | USART_CR1_M);
    if (parity == 1 || parity == 2) cr1 |= USART_CR1_PCE | USART_CR1_M | (parity == 1 ? USART_CR1_PS : 0);     /* 8 data bits + parity = 9 bit frame */
    USART1->CR2 = (USART1->CR2 & ~USART_CR2_STOP) | (stop_bits == 2 ? USART_CR2_STOP_1 : 0);
    USART1->ICR = 0xFFFFFFFFu;
    USART1->CR1 = cr1 | USART_CR1_UE;
}
void tud_cdc_line_coding_cb(uint8_t itf, cdc_line_coding_t const *lc)
{
    if (itf != 1) return;
    if (tud_cdc_n_connected(1)) uart_apply(lc->bit_rate, lc->parity, lc->stop_bits);       /* port open: follow the host */
}
void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts)
{
    (void)rts;
    if (itf != 1) return;
    if (dtr) { cdc_line_coding_t lc; tud_cdc_n_get_line_coding(1, &lc); uart_apply(lc.bit_rate, lc.parity, lc.stop_bits); }
    else uart_apply(38400, 0, 0);                                                          /* closed: back to the radio's rate */
}
