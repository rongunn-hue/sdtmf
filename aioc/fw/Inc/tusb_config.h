#ifndef _TUSB_CONFIG_H_
#define _TUSB_CONFIG_H_
#define BOARD_TUD_RHPORT      0
#define CFG_TUSB_OS           OPT_OS_NONE
#define CFG_TUSB_DEBUG        0
#define CFG_TUD_ENABLED       1
#define CFG_TUD_MAX_SPEED     OPT_MODE_FULL_SPEED
#define CFG_TUSB_MEM_SECTION
#define CFG_TUSB_MEM_ALIGN    __attribute__ ((aligned(4)))
#define CFG_TUD_ENDPOINT0_SIZE 8
#define CFG_TUD_CDC               2     /* 0: modem commands, 1: radio serial pipe */
#define CFG_TUD_DFU_RUNTIME       1
#define CFG_TUD_CDC_RX_BUFSIZE   256
#define CFG_TUD_CDC_TX_BUFSIZE   512
#define CFG_TUD_CDC_EP_BUFSIZE   64
#endif
