/* USB descriptors: two CDC serial ports (modem commands, radio serial) + DFU runtime interface (so `dfu-util -e` can reboot into the ST bootloader).
 * VID/PID 1209:0001 is the pid.codes test PID (private use). Descriptor layout adapted from the AIOC project (MIT) and the TinyUSB examples (MIT). */
#include "tusb.h"
#include "stm32f3xx_hal.h"

enum { ITF_CDC = 0, ITF_CDC_DATA, ITF_CDC2, ITF_CDC2_DATA, ITF_DFU_RT, ITF_TOTAL };
enum { STR_LANG = 0, STR_MANUF, STR_PRODUCT, STR_SERIAL, STR_CDC, STR_CDC2, STR_DFU };
#define EPNUM_CDC_NOTIF 0x81
#define EPNUM_CDC_OUT   0x02
#define EPNUM_CDC_IN    0x82
#define EPNUM_CDC2_NOTIF 0x83
#define EPNUM_CDC2_OUT   0x04
#define EPNUM_CDC2_IN    0x84

static const tusb_desc_device_t desc_device = {
    .bLength = sizeof(tusb_desc_device_t), .bDescriptorType = TUSB_DESC_DEVICE, .bcdUSB = 0x0200,
    .bDeviceClass = TUSB_CLASS_MISC, .bDeviceSubClass = MISC_SUBCLASS_COMMON, .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE, .idVendor = 0x1209, .idProduct = 0x0001, .bcdDevice = 0x0001,
    .iManufacturer = STR_MANUF, .iProduct = STR_PRODUCT, .iSerialNumber = STR_SERIAL, .bNumConfigurations = 1
};
uint8_t const *tud_descriptor_device_cb(void) { return (uint8_t const *)&desc_device; }

#define CONFIG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + 2 * TUD_CDC_DESC_LEN + TUD_DFU_RT_DESC_LEN)
static const uint8_t desc_cfg[] = {
    TUD_CONFIG_DESCRIPTOR(1, ITF_TOTAL, 0, CONFIG_TOTAL_LEN, 0x00, 100),
    TUD_CDC_DESCRIPTOR(ITF_CDC, STR_CDC, EPNUM_CDC_NOTIF, 8, EPNUM_CDC_OUT, EPNUM_CDC_IN, CFG_TUD_CDC_EP_BUFSIZE),
    TUD_CDC_DESCRIPTOR(ITF_CDC2, STR_CDC2, EPNUM_CDC2_NOTIF, 8, EPNUM_CDC2_OUT, EPNUM_CDC2_IN, CFG_TUD_CDC_EP_BUFSIZE),
    TUD_DFU_RT_DESCRIPTOR(ITF_DFU_RT, STR_DFU, DFU_ATTR_WILL_DETACH | DFU_ATTR_CAN_UPLOAD | DFU_ATTR_CAN_DOWNLOAD, 255, 2048)
};
uint8_t const *tud_descriptor_configuration_cb(uint8_t index) { (void)index; return desc_cfg; }

static uint32_t crc32_buf(const uint8_t *p, uint32_t n)
{
    uint32_t c = 0xFFFFFFFFu;
    while (n--) { c ^= *p++; for (int j = 0; j < 8; j++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
    return ~c;
}
static const char *serial_str(void)                       /* same recipe as the stock AIOC: CRC32 of the 96-bit unique ID */
{
    static char s[9]; uint32_t v = crc32_buf((const uint8_t *)UID_BASE, 12);
    for (int i = 0; i < 8; i++) { uint32_t nb = v >> 28; s[i] = (char)(nb < 10 ? '0' + nb : 'a' + nb - 10); v <<= 4; }
    return s;
}
uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid)
{
    static uint16_t buf[33]; const char *s = 0; (void)langid;
    switch (index) {
    case STR_LANG: buf[1] = 0x0409; buf[0] = (uint16_t)((TUSB_DESC_STRING << 8) | 4); return buf;
    case STR_MANUF: s = "SDTMF"; break;
    case STR_PRODUCT: s = "SDTMF Modem (AIOC hardware)"; break;
    case STR_SERIAL: s = serial_str(); break;
    case STR_CDC: s = "SDTMF modem commands"; break;
    case STR_CDC2: s = "Radio serial (CAT)"; break;
    case STR_DFU: s = "SDTMF DFU Runtime"; break;
    default: return 0;
    }
    uint8_t n = 0; while (s[n] && n < 32) { buf[1 + n] = (uint16_t)s[n]; n++; }
    buf[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * n + 2));
    return buf;
}

/* DFU_DETACH: reboot into the ST ROM bootloader through a timed watchdog reset (see main.c SystemReset), as in the stock AIOC firmware. */
void tud_dfu_runtime_reboot_to_dfu_cb(void)
{
    __HAL_RCC_WWDG_CLK_ENABLE();
    WWDG_HandleTypeDef h = { .Instance = WWDG, .Init = { .Prescaler = WWDG_PRESCALER_1, .Window = 0x7F, .Counter = 0x50, .EWIMode = WWDG_EWI_DISABLE } };
    HAL_WWDG_Init(&h);
}
