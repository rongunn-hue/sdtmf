/* SDTMF receive test app: key T = read a text file from the SD card, encode it as SDTMF frames and stream the audio back over USB serial (stands in for the DAC/AIOC;
 * NO radio, NO PTT, nothing is transmitted). Key R = receive 48 kHz 16-bit samples sent by tools/sdtmfsend.py over USB serial (stands in for the AIOC),
 * decode them with the streaming SDTMF receiver (src/sdtmf), keep the text in RAM, then write it as a new file on the SANDBOX card.
 * All other keys are those of sdiowrite (below). No radio, no transmitter.
 *
 * SDIO test, now WITH ONE WRITE FUNCTION (key W): stores a file sent by tools/sdiosend.py as RNG.BIN in the root of the FAT32 card.
 * SAFETY: refuses unless the volume label is SANDBOX, refuses if RNG.BIN exists, needs a free root slot and a contiguous free cluster run.
 * Order: data sectors (each read back and compared), both FAT copies, directory entry last. Runs at 24 MHz, 4-bit bus when the card accepts ACMD6 (checked in sd_start), else 1-bit. Based on sdiotest.c:
 * test of the SDIO peripheral on the board's microSD slot (4-bit mode with 1-bit fallback, polled, no DMA).
 * Pins: D0 PC8, D1 PC9, D2 PC10, D3 PC11, CK PC12, CMD PD2 (all AF12). Card commands used: CMD0/8/55/41/2/3/9/7/13 and CMD17/18/12 (read). NO write command exists here.
 * Keys (0x01 + letter): i = start card, print type/RCA/size; z = i + read sector 0; s = i + read speed test at several clocks; D = DFU.
 * NOTE: a card that was last used in SPI mode (sdread/sdwrite) stays in SPI mode until its power is cut: unplug USB once, then test.
 * Register layout from RM0090 (written from memory, checked against behaviour; status bits are printed on any failure). */
#include <stdint.h>
#include <string.h>
#include <libopencm3/stm32/rcc.h>
#include <libopencm3/stm32/gpio.h>
#include "board.h"
#include "sdtmf.h"

#define R(o) (*(volatile uint32_t *)(0x40012C00u + (o)))
#define POWER R(0x00)
#define CLKCR R(0x04)
#define ARG   R(0x08)
#define CMDR  R(0x0C)
#define RESP1 R(0x14)
#define RESP2 R(0x18)
#define RESP3 R(0x1C)
#define RESP4 R(0x20)
#define DTIMER R(0x24)
#define DLEN  R(0x28)
#define DCTRL R(0x2C)
#define STA   R(0x34)
#define ICR   R(0x38)
#define FIFO  R(0x80)
#define B(n) (1u << (n))
#define ST_CCRCFAIL B(0)
#define ST_DCRCFAIL B(1)
#define ST_CTIMEOUT B(2)
#define ST_DTIMEOUT B(3)
#define ST_RXOVERR  B(5)
#define ST_CMDREND  B(6)
#define ST_CMDSENT  B(7)
#define ST_STBITERR B(9)
#define ST_RXDAVL   B(21)

static uint16_t rca;
static int sdhc, ready;
static uint32_t csize_kib;
static uint8_t buf[512];
static uint32_t last_sta;

static void pins_init(void)
{
	rcc_periph_clock_enable(RCC_GPIOC); rcc_periph_clock_enable(RCC_GPIOD);
	gpio_mode_setup(GPIOC, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO8 | GPIO9 | GPIO10 | GPIO11);
	gpio_mode_setup(GPIOC, GPIO_MODE_AF, GPIO_PUPD_NONE, GPIO12);
	gpio_mode_setup(GPIOD, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO2);
	gpio_set_output_options(GPIOC, GPIO_OTYPE_PP, GPIO_OSPEED_50MHZ, GPIO8 | GPIO9 | GPIO10 | GPIO11 | GPIO12);
	gpio_set_output_options(GPIOD, GPIO_OTYPE_PP, GPIO_OSPEED_50MHZ, GPIO2);
	gpio_set_af(GPIOC, GPIO_AF12, GPIO8 | GPIO9 | GPIO10 | GPIO11 | GPIO12);
	gpio_set_af(GPIOD, GPIO_AF12, GPIO2);
}

static int bus4;                                                   /* 1 = card and SDIO both on the 4-bit bus (WIDBUS = CLKCR bits 12:11) */
static void setclk(uint32_t div) { CLKCR = B(8) | (bus4 ? B(11) : 0) | div; }   /* CLKEN, bus width, SDIO_CK = 48 MHz / (div + 2) */
static uint32_t sum;
static int read_blocks(uint32_t lba, uint32_t n, uint8_t *dst);

#define NONE 0
#define SHORT 1
#define LONG 2
/* returns 0 ok, -1 timeout, -2 crc */
static int cmd(unsigned idx, uint32_t arg, int rt, uint32_t *r)
{
	if (idx & 0x80) {                                             /* ACMD: CMD55 first */
		uint32_t t;
		if (cmd(55, (uint32_t)rca << 16, SHORT, &t)) return -1;
		idx &= 0x7F;
	}
	ICR = 0xC007FF;
	ARG = arg;
	CMDR = B(10) | (idx & 0x3F) | (rt == SHORT ? B(6) : rt == LONG ? (B(6) | B(7)) : 0);
	uint32_t t0 = board_millis(), s;
	do {
		s = STA;
		if (rt == NONE ? (s & ST_CMDSENT) : (s & (ST_CMDREND | ST_CTIMEOUT | ST_CCRCFAIL))) break;
	} while (board_millis() - t0 < 100);
	last_sta = s;
	if (rt == NONE) return (s & ST_CMDSENT) ? 0 : -1;
	if (s & ST_CTIMEOUT) return -1;
	if ((s & ST_CCRCFAIL) && idx != 41 && idx != 2 && idx != 9) return -2;   /* R3 (ACMD41) and R2 carry no matching CRC7 */
	if (!(s & (ST_CMDREND | ST_CCRCFAIL))) return -1;
	r[0] = RESP1;
	if (rt == LONG) { r[1] = RESP2; r[2] = RESP3; r[3] = RESP4; }
	return 0;
}

static int sd_start(void)
{
	uint32_t r[4]; int e;
	pins_init();
	bus4 = 0;                                                       /* a reset card is on the 1-bit bus: the SDIO block must start there too */
	rca = 0;                                                     /* a reset card answers to RCA 0 only */
	RCC_APB2ENR |= B(11);                                          /* SDIOEN */
	POWER = 3;
	board_delay_ms(5);
	setclk(118);                                                    /* 400 kHz for card setup */
	board_delay_ms(5);
	ready = 0;
	cmd(0, 0, NONE, 0);
	board_delay_ms(2);
	e = cmd(8, 0x1AA, SHORT, r);
	int v2 = (e == 0 && (r[0] & 0xFFF) == 0x1AA);
	if (e == -1) pr("CMD8: no answer (STA=%08lx). Card absent, or still in SPI mode from sdread/sdwrite: unplug USB once.\r\n", (unsigned long)last_sta);
	uint32_t t0 = board_millis(); uint32_t ocr = 0;
	for (;;) {
		e = cmd(0x80 | 41, v2 ? 0x40FF8000u : 0x00FF8000u, SHORT, r);
		if (e == 0 && (r[0] & B(31))) { ocr = r[0]; break; }
		if (board_millis() - t0 > 1500) { pr("ACMD41 did not finish (e=%d STA=%08lx)\r\n", e, (unsigned long)last_sta); return -1; }
		board_poll(); board_delay_ms(5);
	}
	sdhc = (ocr & B(30)) != 0;
	if (cmd(2, 0, LONG, r)) { pr("CMD2 failed\r\n"); return -1; }
	if (cmd(3, 0, SHORT, r)) { pr("CMD3 failed\r\n"); return -1; }
	rca = (uint16_t)(r[0] >> 16);
	if (cmd(9, (uint32_t)rca << 16, LONG, r)) { pr("CMD9 failed\r\n"); return -1; }
	csize_kib = (r[0] >> 30) == 1 ? ((((r[1] & 0x3F) << 16) | (r[2] >> 16)) + 1) * 512u : 0;
	if (cmd(7, (uint32_t)rca << 16, SHORT, r)) { pr("CMD7 failed\r\n"); return -1; }
	if (!sdhc && cmd(16, 512, SHORT, r)) { pr("CMD16 failed\r\n"); return -1; }
	bus4 = 0;
	/* 4-bit bus: ACMD6 (arg 2) tells the card, WIDBUS tells the SDIO block. Sector 0 is read both ways and compared; any doubt -> back to 1-bit. */
	{
		uint32_t s1, s4, rr[4];
		sum = 0; int e1 = read_blocks(0, 1, 0); s1 = sum;
		if (e1 == 0 && cmd(0x80 | 6, 2, SHORT, rr) == 0) {
			bus4 = 1; setclk(118);
			sum = 0; int e4 = read_blocks(0, 1, 0); s4 = sum;
			if (e4 != 0 || s4 != s1) {
				bus4 = 0; setclk(118);
				cmd(0x80 | 6, 0, SHORT, rr);
				pr("4-bit check FAILED (e=%d sum %08lx vs %08lx): staying on 1-bit\r\n", e4, (unsigned long)s4, (unsigned long)s1);
			}
		} else pr("4-bit not enabled (read or ACMD6 failed): staying on 1-bit\r\n");
	}
	ready = 1;
	pr("Card up via SDIO (%d-bit bus): %s, RCA %04x, OCR %08lx, %s", bus4 ? 4 : 1, v2 ? "SD v2+" : "SD v1", rca, (unsigned long)ocr, sdhc ? "block addressing" : "byte addressing");
	if (csize_kib) pr(", capacity %lu MiB\r\n", (unsigned long)(csize_kib / 1024)); else pr(", capacity not decoded (CSD v1)\r\n");
	return 0;
}

static int wait_tran(void)
{
	uint32_t r, t0 = board_millis();
	while (board_millis() - t0 < 500) {
		if (cmd(13, (uint32_t)rca << 16, SHORT, &r) == 0 && (r & 0x1E00) == 0x800) return 0;
	}
	return -1;
}

/* read n blocks starting at lba into dst (dst must hold n*512 bytes, or NULL to discard but sum); returns 0 ok */
static int read_blocks(uint32_t lba, uint32_t n, uint8_t *dst)
{
	uint32_t r, w, cnt = 0, t0;
	if (wait_tran()) { pr("card not in transfer state\r\n"); return -1; }
	DTIMER = 0xFFFFFF;
	DLEN = 512 * n;
	DCTRL = (9u << 4) | B(1);                                      /* 512-byte block, card to host, not yet enabled */
	ICR = 0xC007FF;
	if (cmd(n > 1 ? 18 : 17, sdhc ? lba : lba * 512, SHORT, &r)) { pr("read cmd refused (STA=%08lx)\r\n", (unsigned long)last_sta); return -1; }
	DCTRL |= B(0);                                                 /* DTEN */
	t0 = board_millis();
	while (cnt < 128 * n) {
		uint32_t s = STA;
		if (s & (ST_DCRCFAIL | ST_DTIMEOUT | ST_RXOVERR | ST_STBITERR)) { last_sta = s; pr("data error at word %lu: STA=%08lx\r\n", (unsigned long)cnt, (unsigned long)s); break; }
		if (s & ST_RXDAVL) {
			w = FIFO; sum = sum * 31 + w;
			if (dst) { dst[cnt * 4] = w; dst[cnt * 4 + 1] = w >> 8; dst[cnt * 4 + 2] = w >> 16; dst[cnt * 4 + 3] = w >> 24; }
			cnt++;
			if ((cnt & 127) == 0) board_poll();
			t0 = board_millis();
		} else if (board_millis() - t0 > 1000) { pr("data timeout at word %lu\r\n", (unsigned long)cnt); break; }
	}
	if (n > 1) cmd(12, 0, SHORT, &r);
	return cnt == 128 * n ? 0 : -1;
}

static void speed_test(void)
{
	static const uint32_t divs[] = { 118, 22, 10, 4, 2, 0 };
	uint32_t ref = 0; int have = 0;
	const uint32_t N = 256;                                         /* 128 KiB */
	for (unsigned i = 0; i < sizeof divs / sizeof divs[0]; i++) {
		setclk(divs[i]);
		board_delay_ms(2);
		sum = 0;
		uint32_t t0 = board_millis();
		int e = read_blocks(0, N, 0);
		uint32_t ms = board_millis() - t0;
		pr("%5lu kHz: %s, %lu ms, %lu KB/s, checksum %08lx%s\r\n", (unsigned long)(48000 / (divs[i] + 2)), e ? "FAILED" : "ok",
		   (unsigned long)ms, ms ? (unsigned long)(N * 512 / 1024 * 1000 / ms) : 0ul, (unsigned long)sum,
		   (e || !have) ? "" : (sum == ref ? " (same data)" : " (DIFFERENT DATA)"));
		if (!e && !have) { ref = sum; have = 1; }
		if (e) break;
	}
	setclk(118);
}

static int write_blocks(uint32_t lba, uint32_t n, const uint8_t *src)
{
	uint32_t r, cnt = 0, t0, w;
	if (wait_tran()) { pr("card not in transfer state (write)\r\n"); return -1; }
	DTIMER = 0xFFFFFF;
	DLEN = 512 * n;
	DCTRL = (9u << 4);                                             /* 512-byte block, host to card */
	ICR = 0xC007FF;
	if (cmd(n > 1 ? 25 : 24, sdhc ? lba : lba * 512, SHORT, &r)) { pr("write cmd refused (STA=%08lx)\r\n", (unsigned long)last_sta); return -1; }
	DCTRL |= B(0);
	t0 = board_millis();
	while (cnt < 128 * n) {
		uint32_t s = STA;
		if (s & (ST_DCRCFAIL | ST_DTIMEOUT | B(4) | ST_STBITERR)) { pr("write data error at word %lu: STA=%08lx\r\n", (unsigned long)cnt, (unsigned long)s); return -1; }
		if (!(s & B(16))) { memcpy(&w, src + cnt * 4, 4); FIFO = w; cnt++; t0 = board_millis(); }
		else if (board_millis() - t0 > 1000) { pr("write timeout at word %lu\r\n", (unsigned long)cnt); return -1; }
	}
	t0 = board_millis();
	while (!(STA & B(8))) {
		if (STA & (ST_DCRCFAIL | ST_DTIMEOUT | B(4))) { pr("write end error STA=%08lx\r\n", (unsigned long)STA); return -1; }
		if (board_millis() - t0 > 1000) { pr("write end timeout\r\n"); return -1; }
	}
	if (n > 1) cmd(12, 0, SHORT, &r);
	return 0;
}

static uint8_t chk[512], rawbuf[4096] __attribute__((aligned(4))), vbuf[4096] __attribute__((aligned(4)));
static int wv1(uint32_t lba)                                       /* write buf (512) to lba, read back, compare */
{
	memcpy(chk, buf, 512);
	if (write_blocks(lba, 1, chk)) return -1;
	if (read_blocks(lba, 1, buf)) return -2;
	if (memcmp(buf, chk, 512)) { pr("VERIFY FAILED at sector %lu\r\n", (unsigned long)lba); return -3; }
	return 0;
}
static uint32_t crc_upd(uint32_t c, const uint8_t *p, uint32_t n)
{
	static const uint32_t t[16] = { 0, 0x1DB71064, 0x3B6E20C8, 0x26D930AC, 0x76DC4190, 0x6B6B51F4, 0x4DB26158, 0x5005713C,
		0xEDB88320, 0xF00F9344, 0xD6D6A3E8, 0xCB61B38C, 0x9B64C2B0, 0x86D3D2D4, 0xA00AE278, 0xBDBDF21C };
	while (n--) { c ^= *p++; c = (c >> 4) ^ t[c & 15]; c = (c >> 4) ^ t[c & 15]; }
	return c;
}
static uint32_t le32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint32_t le16(const uint8_t *p) { return p[0] | p[1] << 8; }
static int raw_wait(uint32_t ms) { uint32_t t0 = board_millis(); while (board_raw_left()) { board_poll(); if (board_millis() - t0 > ms) return -1; } return 0; }

static void do_file(void)
{
	uint8_t hdr[19];                                                /* len, crc32, 8.3 name (11 bytes) */
	uint32_t old_c = 0;                                             /* first cluster of a file being replaced (APP.BIN only) */
	pr("\r\n=== SDIO file write (SANDBOX only) ===\r\n");
	if (sd_start()) return;
	setclk(0);                                                      /* 24 MHz */
	board_delay_ms(2);
	if (read_blocks(0, 1, buf)) return;
	if (buf[510] != 0x55 || buf[511] != 0xAA) { pr("No MBR; refusing.\r\n"); return; }
	uint32_t vbr = 0;
	for (int i = 0; i < 4 && !vbr; i++) { const uint8_t *p = buf + 0x1BE + 16 * i; if (p[4] == 0x0B || p[4] == 0x0C) vbr = le32(p + 8); }
	if (!vbr || read_blocks(vbr, 1, buf)) { pr("No FAT32 partition; refusing.\r\n"); return; }
	if (le16(buf + 11) != 512 || le16(buf + 22) != 0 || memcmp(buf + 82, "FAT32   ", 8) != 0) { pr("Not a plain FAT32 volume; refusing.\r\n"); return; }
	uint32_t spc = buf[13], rsvd = le16(buf + 14), nfats = buf[16], fatsz = le32(buf + 36), rootclus = le32(buf + 44);
	if (!spc || !nfats || !fatsz || rootclus < 2) { pr("Bad boot sector; refusing.\r\n"); return; }
	pr("SEND HDR\r\n");
	board_raw_expect(hdr, 19);
	if (raw_wait(15000)) { board_raw_expect(0, 0); pr("no header received\r\n"); return; }
	uint32_t len = le32(hdr), want_crc = le32(hdr + 4);
	for (int i = 8; i < 19; i++) if (!((hdr[i] >= 'A' && hdr[i] <= 'Z') || (hdr[i] >= '0' && hdr[i] <= '9') || hdr[i] == ' ')) { pr("bad file name\r\n"); return; }
	int is_app = memcmp(hdr + 8, "APP     BIN", 11) == 0;
	uint32_t fat_start = vbr + rsvd, first_data = fat_start + nfats * fatsz, root_lba = first_data + (rootclus - 2) * spc;
	int label = 0, exists = 0, end = 0; int32_t slot_s = -1, slot_i = 0, ms_s = -1, ms_i = 0;
	for (uint32_t s = 0; s < spc && !end; s++) {
		if (read_blocks(root_lba + s, 1, buf)) return;
		for (int i = 0; i < 512; i += 32) {
			const uint8_t *e = buf + i;
			if (e[0] == 0x00 || e[0] == 0xE5) { if (slot_s < 0) { slot_s = (int32_t)s; slot_i = i; } if (e[0] == 0x00) { end = 1; break; } continue; }
			if (e[11] == 0x0F) continue;
			if ((e[11] & 0x08) && memcmp(e, "SANDBOX    ", 11) == 0) label = 1;
			else if (memcmp(e, hdr + 8, 11) == 0) { exists = 1; ms_s = (int32_t)s; ms_i = i; old_c = (uint32_t)le16(e + 20) << 16 | le16(e + 26); }
		}
	}
	if (!label) { pr("Volume label is not SANDBOX; refusing to write to this card.\r\n"); return; }
	if (exists && !is_app) { pr("%.11s already exists; not overwriting.\r\n", (char *)hdr + 8); return; }
	if (exists) { slot_s = ms_s; slot_i = ms_i; }                  /* APP.BIN is replaced in place (new data is written and linked first, the old chain is freed last) */
	if (slot_s < 0) { pr("No free directory slot in the first root cluster.\r\n"); return; }
	if (!len || len > 64u * 1024 * 1024) { pr("bad length %lu\r\n", (unsigned long)len); return; }
	uint32_t nsec = (len + 511) / 512, ncl = (nsec + spc - 1) / spc;
	uint32_t c0 = 0, run = 0;                                       /* contiguous free run of ncl clusters */
	for (uint32_t f = 0; f < 512 && run != ncl; f++) {
		if (read_blocks(fat_start + f, 1, buf)) return;
		for (uint32_t j = (f == 0 ? 2 : 0); j < 128; j++) {
			if ((le32(buf + j * 4) & 0x0FFFFFFFu) == 0) { if (!run) c0 = f * 128 + j; if (++run == ncl) break; } else { run = 0; c0 = 0; }
		}
		if (run == ncl) break;
	}
	if (run != ncl || !c0) { pr("no contiguous free run of %lu clusters in the first 512 FAT sectors\r\n", (unsigned long)ncl); return; }
	pr("READY %lu bytes, %lu sectors, clusters %lu..%lu, root dir sector %lu slot %ld\r\n", (unsigned long)len, (unsigned long)nsec,
	   (unsigned long)c0, (unsigned long)(c0 + ncl - 1), (unsigned long)(root_lba + slot_s), (long)slot_i / 32);
	uint32_t data_lba = first_data + (c0 - 2) * spc, crc = 0xFFFFFFFFu, tw = 0, tv = 0, t0 = board_millis();
	for (uint32_t off = 0; off < nsec;) {
		uint32_t k = nsec - off > 8 ? 8 : nsec - off;
		board_raw_expect(rawbuf, k * 512);
		if (raw_wait(5000)) { board_raw_expect(0, 0); pr("E chunk timeout at sector %lu\r\n", (unsigned long)off); return; }
		uint32_t a = board_millis();
		if (write_blocks(data_lba + off, k, rawbuf)) { pr("E write failed at sector %lu\r\n", (unsigned long)off); return; }
		uint32_t b = board_millis();
		if (read_blocks(data_lba + off, k, vbuf)) { pr("E readback failed at sector %lu\r\n", (unsigned long)off); return; }
		uint32_t c = board_millis();
		if (memcmp(vbuf, rawbuf, k * 512)) { pr("E VERIFY FAILED at sector %lu\r\n", (unsigned long)off); return; }
		tw += b - a; tv += c - b;
		uint32_t nb = k * 512; if ((off + k) * 512 > len) nb = len - off * 512;
		crc = crc_upd(crc, rawbuf, nb);
		off += k;
		pr("K\r\n");
	}
	crc = ~crc;
	if (crc != want_crc) { pr("CRC MISMATCH: received %08lx, header %08lx. Data written but NOT linked into the filesystem.\r\n", (unsigned long)crc, (unsigned long)want_crc); return; }
	uint32_t total = board_millis() - t0;
	for (uint32_t k = 0; k < nfats; k++) {                         /* both FATs: chain c0..c0+ncl-1 */
		for (uint32_t fs = c0 / 128; fs <= (c0 + ncl - 1) / 128; fs++) {
			uint32_t l = fat_start + k * fatsz + fs;
			if (read_blocks(l, 1, buf)) return;
			for (uint32_t j = 0; j < 128; j++) {
				uint32_t cl = fs * 128 + j;
				if (cl < c0 || cl > c0 + ncl - 1) continue;
				uint32_t v = (cl == c0 + ncl - 1) ? 0x0FFFFFFFu : cl + 1;
				buf[j * 4] = (uint8_t)v; buf[j * 4 + 1] = (uint8_t)(v >> 8); buf[j * 4 + 2] = (uint8_t)(v >> 16); buf[j * 4 + 3] = (uint8_t)(v >> 24);
			}
			if (wv1(l)) return;
		}
	}
	if (read_blocks(root_lba + slot_s, 1, buf)) return;
	uint8_t *e = buf + slot_i;
	memset(e, 0, 32);
	memcpy(e, hdr + 8, 11);
	e[11] = 0x20;
	uint16_t date = (uint16_t)(((2026 - 1980) << 9) | (11 << 5) | 30), tm = (uint16_t)((6 << 11) | (40 << 5));
	e[14] = (uint8_t)tm; e[15] = (uint8_t)(tm >> 8); e[16] = (uint8_t)date; e[17] = (uint8_t)(date >> 8); e[18] = (uint8_t)date; e[19] = (uint8_t)(date >> 8);
	e[20] = (uint8_t)(c0 >> 16); e[21] = (uint8_t)(c0 >> 24);
	e[22] = (uint8_t)tm; e[23] = (uint8_t)(tm >> 8); e[24] = (uint8_t)date; e[25] = (uint8_t)(date >> 8);
	e[26] = (uint8_t)c0; e[27] = (uint8_t)(c0 >> 8);
	e[28] = (uint8_t)len; e[29] = (uint8_t)(len >> 8); e[30] = (uint8_t)(len >> 16); e[31] = (uint8_t)(len >> 24);
	if (wv1(root_lba + slot_s)) return;
	if (old_c >= 2) {                                              /* free the replaced file's cluster chain in every FAT copy */
		uint32_t c = old_c; int guard = 0;
		while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 70000) {
			uint32_t nx = 0;
			for (uint32_t k = 0; k < nfats; k++) {
				uint32_t l = fat_start + k * fatsz + c / 128;
				if (read_blocks(l, 1, buf)) return;
				if (k == 0) nx = le32(buf + (c % 128) * 4) & 0x0FFFFFFFu;
				buf[(c % 128) * 4] = buf[(c % 128) * 4 + 1] = buf[(c % 128) * 4 + 2] = buf[(c % 128) * 4 + 3] = 0;
				if (wv1(l)) return;
			}
			c = nx;
		}
	}
	pr("OK: wrote %.11s (%lu bytes, crc %08lx)%s; every sector read back and compared.\r\n", (char *)hdr + 8, (unsigned long)len, (unsigned long)crc, old_c ? ", old copy freed" : "");
	pr("SDIO at 24 MHz %d-bit: write %lu ms (%lu KB/s), read-back %lu ms (%lu KB/s), whole loop incl. USB %lu ms\r\n", bus4 ? 4 : 1, (unsigned long)tw,
	   tw ? (unsigned long)(nsec / 2 * 1000 / tw) : 0ul, (unsigned long)tv, tv ? (unsigned long)(nsec / 2 * 1000 / tv) : 0ul, (unsigned long)total);
}

/* ---------------- SDTMF receive from host-fed samples ---------------- */
static sdtmf_stream_t ST;
#define TXT_MAX 16384
static char rxtxt[TXT_MAX + 512] __attribute__((aligned(4)));

#define DEMCR (*(volatile uint32_t *)0xE000EDFCu)
#define DWT_CTRL (*(volatile uint32_t *)0xE0001000u)
#define DWT_CYC (*(volatile uint32_t *)0xE0001004u)

/* store data as a NEW file name11 in the root of the SANDBOX card. Refuses on any doubt; every sector is read back and compared. */
static int put_new_file(const char *name11, const uint8_t *data, uint32_t len)
{
	if (sd_start()) return -1;
	setclk(0); board_delay_ms(2);
	if (read_blocks(0, 1, buf)) return -1;
	if (buf[510] != 0x55 || buf[511] != 0xAA) { pr("No MBR; refusing.\r\n"); return -1; }
	uint32_t vbr = 0;
	for (int i = 0; i < 4 && !vbr; i++) { const uint8_t *p = buf + 0x1BE + 16 * i; if (p[4] == 0x0B || p[4] == 0x0C) vbr = le32(p + 8); }
	if (!vbr || read_blocks(vbr, 1, buf)) { pr("No FAT32 partition; refusing.\r\n"); return -1; }
	if (le16(buf + 11) != 512 || le16(buf + 22) != 0 || memcmp(buf + 82, "FAT32   ", 8) != 0) { pr("Not a plain FAT32 volume; refusing.\r\n"); return -1; }
	uint32_t spc = buf[13], rsvd = le16(buf + 14), nfats = buf[16], fatsz = le32(buf + 36), rootclus = le32(buf + 44);
	if (!spc || !nfats || !fatsz || rootclus < 2) { pr("Bad boot sector; refusing.\r\n"); return -1; }
	uint32_t fat_start = vbr + rsvd, first_data = fat_start + nfats * fatsz, root_lba = first_data + (rootclus - 2) * spc;
	int label = 0, exists = 0, end = 0; int32_t slot_s = -1, slot_i = 0;
	for (uint32_t s = 0; s < spc && !end; s++) {
		if (read_blocks(root_lba + s, 1, buf)) return -1;
		for (int i = 0; i < 512; i += 32) {
			const uint8_t *e = buf + i;
			if (e[0] == 0x00 || e[0] == 0xE5) { if (slot_s < 0) { slot_s = (int32_t)s; slot_i = i; } if (e[0] == 0x00) { end = 1; break; } continue; }
			if (e[11] == 0x0F) continue;
			if ((e[11] & 0x08) && memcmp(e, "SANDBOX    ", 11) == 0) label = 1;
			else if (memcmp(e, name11, 11) == 0) exists = 1;
		}
	}
	if (!label) { pr("Volume label is not SANDBOX; refusing to write to this card.\r\n"); return -1; }
	if (exists) { pr("%.11s already exists; not overwriting.\r\n", name11); return -1; }
	if (slot_s < 0) { pr("No free directory slot in the first root cluster.\r\n"); return -1; }
	uint32_t nsec = (len + 511) / 512, ncl = (nsec + spc - 1) / spc;
	uint32_t c0 = 0, run = 0;
	for (uint32_t f = 0; f < 512 && run != ncl; f++) {
		if (read_blocks(fat_start + f, 1, buf)) return -1;
		for (uint32_t j = (f == 0 ? 2 : 0); j < 128; j++) {
			if ((le32(buf + j * 4) & 0x0FFFFFFFu) == 0) { if (!run) c0 = f * 128 + j; if (++run == ncl) break; } else { run = 0; c0 = 0; }
		}
		if (run == ncl) break;
	}
	if (run != ncl || !c0) { pr("no contiguous free run of %lu clusters\r\n", (unsigned long)ncl); return -1; }
	uint32_t data_lba = first_data + (c0 - 2) * spc;
	for (uint32_t off = 0; off < nsec;) {
		uint32_t k = nsec - off > 8 ? 8 : nsec - off;
		memcpy(rawbuf, data + off * 512, k * 512);
		if (write_blocks(data_lba + off, k, rawbuf)) { pr("write failed at sector %lu\r\n", (unsigned long)off); return -1; }
		if (read_blocks(data_lba + off, k, vbuf)) { pr("readback failed at sector %lu\r\n", (unsigned long)off); return -1; }
		if (memcmp(vbuf, rawbuf, k * 512)) { pr("VERIFY FAILED at sector %lu\r\n", (unsigned long)off); return -1; }
		off += k;
	}
	for (uint32_t k = 0; k < nfats; k++) {
		for (uint32_t fs = c0 / 128; fs <= (c0 + ncl - 1) / 128; fs++) {
			uint32_t l = fat_start + k * fatsz + fs;
			if (read_blocks(l, 1, buf)) return -1;
			for (uint32_t j = 0; j < 128; j++) {
				uint32_t cl = fs * 128 + j;
				if (cl < c0 || cl > c0 + ncl - 1) continue;
				uint32_t v = (cl == c0 + ncl - 1) ? 0x0FFFFFFFu : cl + 1;
				buf[j * 4] = (uint8_t)v; buf[j * 4 + 1] = (uint8_t)(v >> 8); buf[j * 4 + 2] = (uint8_t)(v >> 16); buf[j * 4 + 3] = (uint8_t)(v >> 24);
			}
			if (wv1(l)) return -1;
		}
	}
	if (read_blocks(root_lba + slot_s, 1, buf)) return -1;
	uint8_t *e = buf + slot_i;
	memset(e, 0, 32); memcpy(e, name11, 11); e[11] = 0x20;
	uint16_t date = (uint16_t)(((2026 - 1980) << 9) | (12 << 5) | 3), tm = (uint16_t)(12 << 11);      /* fixed 2026-12-03 12:00 (no RTC read here) */
	e[14] = (uint8_t)tm; e[15] = (uint8_t)(tm >> 8); e[16] = (uint8_t)date; e[17] = (uint8_t)(date >> 8); e[18] = (uint8_t)date; e[19] = (uint8_t)(date >> 8);
	e[20] = (uint8_t)(c0 >> 16); e[21] = (uint8_t)(c0 >> 24);
	e[22] = (uint8_t)tm; e[23] = (uint8_t)(tm >> 8); e[24] = (uint8_t)date; e[25] = (uint8_t)(date >> 8);
	e[26] = (uint8_t)c0; e[27] = (uint8_t)(c0 >> 8);
	e[28] = (uint8_t)len; e[29] = (uint8_t)(len >> 8); e[30] = (uint8_t)(len >> 16); e[31] = (uint8_t)(len >> 24);
	if (wv1(root_lba + slot_s)) return -1;
	return 0;
}

static void do_rx(void)
{
	uint8_t hdr[23];                                                /* nsamples u32, baud u32, comp u32, 8.3 name (11) */
	pr("\r\n=== SDTMF receive (host-fed samples; SANDBOX card) ===\r\n");
	pr("SEND RHDR\r\n");
	board_raw_expect(hdr, 23);
	if (raw_wait(15000)) { board_raw_expect(0, 0); pr("no header received\r\n"); return; }
	uint32_t ns = le32(hdr), baud = le32(hdr + 4), comp = le32(hdr + 8);
	for (int i = 12; i < 23; i++) if (!((hdr[i] >= 'A' && hdr[i] <= 'Z') || (hdr[i] >= '0' && hdr[i] <= '9') || hdr[i] == ' ')) { pr("bad file name\r\n"); return; }
	if (!ns || ns > 20u * 48000 * 60 || sdtmf_stream_init(&ST, (int)baud, (int)comp)) { pr("bad parameters\r\n"); return; }
	DEMCR |= 1u << 24; DWT_CTRL |= 1u; DWT_CYC = 0;
	pr("RREADY %lu samples, %lu baud, comp %lu\r\n", (unsigned long)ns, (unsigned long)baud, (unsigned long)comp);
	uint32_t txn = 0, frames = 0, busy = 0, worst = 0; int lastseq = -1, seqgaps = 0, overflow = 0;
	for (uint32_t off = 0; off < ns;) {
		uint32_t k = ns - off > 2048 ? 2048 : ns - off;
		board_raw_expect(rawbuf, k * 2);
		if (raw_wait(5000)) { board_raw_expect(0, 0); pr("E chunk timeout at sample %lu\r\n", (unsigned long)off); return; }
		uint32_t c0 = DWT_CYC;
		const int16_t *p = (const int16_t *)rawbuf; int at = 0;
		while (at < (int)k) {
			sdtmf_rx_t rx; int used = 0;
			int r = sdtmf_stream_push_s16(&ST, p + at, (int)k - at, &rx, &used);
			at += used;
			if (r) {
				frames++;
				if (lastseq >= 0 && rx.seq != (uint8_t)(lastseq + 1)) seqgaps++;
				lastseq = rx.seq;
				
				if (txn + (uint32_t)rx.n > TXT_MAX) overflow = 1; else { memcpy(rxtxt + txn, rx.text, (size_t)rx.n); txn += (uint32_t)rx.n; }
				pr("F seq %u t %u n %d corr %d lane %d\r\n", rx.seq, rx.t, rx.n, rx.corrected, rx.offset);
			}
		}
		uint32_t d = DWT_CYC - c0; busy += d; if (d > worst) worst = d;
		off += k;
		pr("K\r\n");
	}
	uint32_t crc = ~crc_upd(0xFFFFFFFFu, (const uint8_t *)rxtxt, txn);
	uint64_t audio_cyc = (uint64_t)ns * 168000000ull / 48000ull;
	pr("DONE frames %lu, text %lu bytes, seq gaps %d%s, text crc32 %08lx\r\n", (unsigned long)frames, (unsigned long)txn, seqgaps, overflow ? ", TEXT BUFFER OVERFLOW" : "", (unsigned long)crc);
	pr("CPU: receiver used %lu Mcycles for %lu samples = %lu.%02lu%% of real time; worst 2048-sample chunk %lu us (real time 42667 us)\r\n",
	   (unsigned long)(busy / 1000000u), (unsigned long)ns, (unsigned long)((uint64_t)busy * 100 / audio_cyc), (unsigned long)((uint64_t)busy * 10000 / audio_cyc % 100), (unsigned long)(worst / 168u));
	if (!frames || overflow) { pr("nothing stored\r\n"); return; }
	rxtxt[txn++] = '\n';
	memset(rxtxt + txn, 0, 512);
	if (put_new_file((const char *)hdr + 12, (const uint8_t *)rxtxt, txn) == 0)
		pr("OK: wrote %.11s (%lu bytes) to the SANDBOX card; every sector read back and compared.\r\n", (char *)hdr + 12, (unsigned long)txn);
	else pr("card write NOT done\r\n");
}

/* ---------------- SDTMF transmit: SD file -> frames -> audio samples sent back to the host ---------------- */
/* read-only: copy the file name11 from the root of the card into dst (max bytes). returns length or -1 */
static int get_file(const char *name11, uint8_t *dst, uint32_t max)
{
	if (sd_start()) return -1;
	setclk(0); board_delay_ms(2);
	if (read_blocks(0, 1, buf)) return -1;
	if (buf[510] != 0x55 || buf[511] != 0xAA) { pr("No MBR.\r\n"); return -1; }
	uint32_t vbr = 0;
	for (int i = 0; i < 4 && !vbr; i++) { const uint8_t *p = buf + 0x1BE + 16 * i; if (p[4] == 0x0B || p[4] == 0x0C) vbr = le32(p + 8); }
	if (!vbr || read_blocks(vbr, 1, buf)) { pr("No FAT32 partition.\r\n"); return -1; }
	if (le16(buf + 11) != 512 || le16(buf + 22) != 0 || memcmp(buf + 82, "FAT32   ", 8) != 0) { pr("Not a plain FAT32 volume.\r\n"); return -1; }
	uint32_t spc = buf[13], rsvd = le16(buf + 14), nfats = buf[16], fatsz = le32(buf + 36), rootclus = le32(buf + 44);
	if (!spc || spc > 8 || !nfats || !fatsz || rootclus < 2) { pr("Bad boot sector.\r\n"); return -1; }
	uint32_t fat_start = vbr + rsvd, first_data = fat_start + nfats * fatsz, root_lba = first_data + (rootclus - 2) * spc;
	uint32_t c = 0, size = 0; int end = 0;
	for (uint32_t s = 0; s < spc && !end && !c; s++) {
		if (read_blocks(root_lba + s, 1, buf)) return -1;
		for (int i = 0; i < 512; i += 32) {
			const uint8_t *e = buf + i;
			if (e[0] == 0x00) { end = 1; break; }
			if (e[0] == 0xE5 || e[11] == 0x0F || (e[11] & 0x18)) continue;
			if (memcmp(e, name11, 11) == 0) { c = (uint32_t)le16(e + 20) << 16 | le16(e + 26); size = le32(e + 28); break; }
		}
	}
	if (c < 2) { pr("%.11s not found.\r\n", name11); return -1; }
	if (size > max) { pr("file too big (%lu > %lu).\r\n", (unsigned long)size, (unsigned long)max); return -1; }
	uint32_t got = 0, guard = 0;
	while (got < size && c >= 2 && c < 0x0FFFFFF8u && guard++ < 100000) {
		uint32_t lba = first_data + (c - 2) * spc;
		if (read_blocks(lba, spc, rawbuf)) return -1;
		uint32_t n = spc * 512; if (got + n > size) n = size - got;
		memcpy(dst + got, rawbuf, n); got += n;
		if (got >= size) break;
		if (read_blocks(fat_start + c / 128, 1, buf)) return -1;
		c = le32(buf + (c % 128) * 4) & 0x0FFFFFFFu;
	}
	if (got != size) { pr("chain ended early (%lu of %lu).\r\n", (unsigned long)got, (unsigned long)size); return -1; }
	return (int)size;
}

#define MAXFR 256
static uint16_t fr_at[MAXFR], fr_n[MAXFR];
static struct { int nfr, idx, lead, tail, tstate, baud, t; uint8_t sym[SDTMF_MAX_SYMS]; sdtmf_tx_t tx; } G;

static int gen_open_frame(void)
{
	int ns = sdtmf_frame(rxtxt + fr_at[G.idx], fr_n[G.idx], (uint8_t)G.idx, 0, G.t, G.sym);
	if (ns < 0) return -1;
	return sdtmf_tx_start(&G.tx, G.sym, ns, G.baud);
}

/* next n samples of the transmit stream: lead silence, frames back to back, tail silence */
static void gen_samples(int16_t *out, int n)
{
	int w = 0;
	while (w < n) {
		if (G.tstate == 0) { if (G.lead > 0) { out[w++] = 0; G.lead--; continue; } G.tstate = 1; G.idx = 0; gen_open_frame(); }
		if (G.tstate == 1) {
			float f[64]; int k = n - w > 64 ? 64 : n - w;
			int g = sdtmf_tx_samples(&G.tx, f, k);
			for (int i = 0; i < g; i++) out[w++] = (int16_t)(f[i] * 32767.0f);
			if (g < k) { if (++G.idx < G.nfr) gen_open_frame(); else G.tstate = 2; }
			continue;
		}
		if (G.tail > 0) { out[w++] = 0; G.tail--; } else out[w++] = 0;
	}
}

static void do_tx(void)
{
	uint8_t hdr[23];                                                /* baud u32, fec t u32, USB packet pace in us u32, 8.3 name (11) */
	pr("\r\n=== SDTMF transmit-to-host (file from the card -> audio samples over USB serial; no radio) ===\r\n");
	pr("SEND THDR\r\n");
	board_raw_expect(hdr, 23);
	if (raw_wait(15000)) { board_raw_expect(0, 0); pr("no header received\r\n"); return; }
	uint32_t baud = le32(hdr), ft = le32(hdr + 4), pace_us = le32(hdr + 8);
	for (int i = 12; i < 23; i++) if (!((hdr[i] >= 'A' && hdr[i] <= 'Z') || (hdr[i] >= '0' && hdr[i] <= '9') || hdr[i] == ' ')) { pr("bad file name\r\n"); return; }
	if ((baud != 75 && baud != 150 && baud != 300) || ft > 2 || pace_us < 144 || pace_us > 2000) { pr("bad parameters\r\n"); return; }
	int len = get_file((const char *)hdr + 12, (uint8_t *)rxtxt, TXT_MAX);
	if (len < 0) return;
	int m = 0;                                                      /* ASCII only; LF kept (CRLF/CR -> LF); space runs -> one space; no space around LF; trimmed */
	for (int i = 0; i < len; i++) {
		uint8_t ch = (uint8_t)rxtxt[i]; char o;
		if (ch == '\r') { if (i + 1 < len && rxtxt[i + 1] == '\n') continue; ch = '\n'; }
		if (ch == ' ' || ch == '\t' || ch == '\f' || ch == '\v') o = ' ';
		else if (ch == '\n') o = '\n';
		else o = (char)(ch < 128 ? ch : '?');
		if (o == ' ' && (m == 0 || rxtxt[m - 1] == ' ' || rxtxt[m - 1] == '\n')) continue;
		if (o == '\n' && m && rxtxt[m - 1] == ' ') m--;
		if (o == '\n' && m == 0) continue;
		rxtxt[m++] = o;
	}
	while (m && (rxtxt[m - 1] == ' ' || rxtxt[m - 1] == '\n')) m--;
	if (!m) { pr("file is empty\r\n"); return; }
	int nf = 0, at = 0;                                             /* exact 128-char slices; the receiver concatenates */
	while (at < m && nf < MAXFR) {
		int n = m - at > SDTMF_MAX_CHARS ? SDTMF_MAX_CHARS : m - at;
		fr_at[nf] = (uint16_t)at; fr_n[nf] = (uint16_t)n; nf++; at += n;
	}
	if (at < m) { pr("too many frames\r\n"); return; }
	int sps = SDTMF_FS / (int)baud; uint32_t total = 0; uint8_t sym[SDTMF_MAX_SYMS];
	for (int f = 0; f < nf; f++) { int ns = sdtmf_frame(rxtxt + fr_at[f], fr_n[f], (uint8_t)f, 0, (int)ft, sym); if (ns < 0) { pr("frame error\r\n"); return; } total += (uint32_t)ns * (uint32_t)sps; }
	G.nfr = nf; G.idx = 0; G.lead = 4800; G.tail = 4800; G.tstate = 0; G.baud = (int)baud; G.t = (int)ft;
	total += 9600;
	uint32_t crc = ~crc_upd(0xFFFFFFFFu, (const uint8_t *)rxtxt, (uint32_t)m);
	pr("TXSTART %lu samples %d frames %d chars textcrc %08lx\r\n", (unsigned long)total, nf, m, (unsigned long)crc);
	board_set_txpace(pace_us * 168u);
	uint32_t t0 = board_millis(), sent = 0, late = 0; static int16_t ob[240];
	while (sent < total) {
		board_poll();
		uint32_t due = (board_millis() - t0) * 48u + 480u;          /* real-time pace, 10 ms lead (like a DAC clock) */
		uint32_t k = total - sent > 240 ? 240 : total - sent;
		if (sent + k <= due && board_tx_free() >= k * 2) {
			gen_samples(ob, (int)k); usb_write(ob, k * 2); sent += k;
		} else if (board_millis() - t0 > total / 48u + 5000u) { late = 1; break; }
	}
	board_set_txpace(168000);
	pr("\r\nTXEND %lu samples%s, %lu ms\r\n", (unsigned long)sent, late ? " ABORTED (host not reading)" : "", (unsigned long)(board_millis() - t0));
}

/* Read-only RTC report (same text as src/rtcclock show(), so tools/rtc_sync.py get/check work). Never writes the RTC.
 * Every TR read is followed by a DR read, or the date shadow stays frozen. */
static void rtc_show(void)
{
	volatile uint32_t *tr = (volatile uint32_t *)0x40002800, *dr = (volatile uint32_t *)0x40002804, *isr = (volatile uint32_t *)0x4000280C;
	uint32_t bdcr = *(volatile uint32_t *)0x40023870;
	if (!((bdcr & 0x8000) && ((bdcr >> 8) & 3) == 1 && (bdcr & 2))) { pr("RTC: not running (LSE/RTC not enabled)\r\n"); return; }
	uint32_t t = *tr, d = *dr, t2 = *tr, d2 = *dr;
	if (t2 != t) { t = t2; d = d2; }
	#define BC(x) ((unsigned)((((x) >> 4) & 0xF) * 10 + ((x) & 0xF)))
	pr("[TR %08lx DR %08lx] RTC %04u-%02u-%02u %02u:%02u:%02u UTC%s\r\n", (unsigned long)t, (unsigned long)d, 2000 + BC(d >> 16 & 0xFF), BC(d >> 8 & 0x1F), BC(d & 0x3F),
	   BC(t >> 16 & 0x3F), BC(t >> 8 & 0x7F), BC(t & 0x7F), (*isr & (1u << 4)) ? "" : "  (NOT SET since power-up)");
	#undef BC
}

int main(void)
{
	board_k1_bootloader_check();
	board_start();
	uint32_t last = board_millis(); int idle = 0;
	for (;;) {
		board_poll();
		int c = board_rx_char();
		if (c == 'i') { pr("\r\n[i] SDIO init\r\n"); sd_start(); pr("=== done ===\r\n"); idle = 0; }
		else if (c == 'z') {
			pr("\r\n[z] init + sector 0\r\n");
			if (!sd_start() && !read_blocks(0, 1, buf)) pr("sector 0 ok: signature %02x%02x, first bytes %02x %02x %02x, partition 1 start %lu\r\n",
				buf[510], buf[511], buf[0], buf[1], buf[2], (unsigned long)(buf[454] | buf[455] << 8 | buf[456] << 16 | (uint32_t)buf[457] << 24));
			pr("=== done ===\r\n"); idle = 0;
		}
		else if (c == 's') { pr("\r\n[s] read speed test (128 KiB from sector 0)\r\n"); if (!sd_start()) speed_test(); pr("=== done ===\r\n"); idle = 0; }
		else if (c == 'T') { do_tx(); pr("=== done ===\r\n"); idle = 0; }
		else if (c == 'R') { do_rx(); pr("=== done ===\r\n"); idle = 0; }
		else if (c == 'g') { rtc_show(); idle = 0; }
		else if (c == 'W') { do_file(); pr("=== done ===\r\n"); idle = 0; }
		else if (c == 'D') { pr("rebooting into DFU...\r\n"); board_delay_ms(300); board_enter_dfu(); }
		if (board_millis() - last >= 1000) {
			last = board_millis(); led_toggle();
			if (++idle % 5 == 0) pr("SDTMF rx/tx test ready. R receive, T transmit-to-host, i init, z sector 0, s speed test, W file write, g RTC read.\r\n");
		}
	}
}
