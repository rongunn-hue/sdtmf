/* SDTMF modem on the AIOC hardware: line commands on the USB serial port, streaming receive, self test, (build option) transmit.
 * Serial commands (one per line):  ? help | I info | A<1-10> capture audio | S self test (no radio needed) | L0/L1 level meter | B75/B150/B300 baud | C0/C1 compensation
 *   R = ask the radio for its RSSI (read-only).  TX build only: K<call> set my callsign | M<dst> <text> send an addressed message ("DST DE SRC: ...", up to 4 frames)
 *   N<dst> <text> = same as M but WITHOUT the " DE SRC" end signature (a non-final burst of a message the host splits; the host ends it with M)
 *   after listen-before-talk | Q0/Q1 listen-before-talk off/on | H<n> busy threshold (raw RSSI) | V<1-100> output level % | X abort.  Received frames are printed as "RX ...". */
#include "modem.h"
#include "audio.h"
#include "ptt.h"
#include "led.h"
#include "radio.h"
#include "addr.h"
#include "tusb.h"
#include "stm32f3xx_hal.h"
#include "sdtmf.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#define FW_VERSION "sdtmf-aioc 0.10.1"
#ifdef AIOC_ALLOW_TX
#define FW_VARIANT "TX-ENABLED"
#else
#define FW_VARIANT "rx-only"
#endif
extern char _ebss;
extern uint32_t ram_probe_result[5];

static void out(const char *fmt, ...)
{
    char b[200]; va_list ap; va_start(ap, fmt); int n = vsnprintf(b, sizeof b, fmt, ap); va_end(ap);
    if (n <= 0 || !tud_cdc_connected()) return;
    if (n > (int)sizeof b - 1) n = (int)sizeof b - 1;
    for (int at = 0; at < n;) {                                  /* never block on a host that is not reading: give up after a short wait */
        uint32_t room = tud_cdc_write_available();
        if (!room) { tud_cdc_write_flush(); for (int k = 0; k < 200 && !tud_cdc_write_available(); k++) app_service(); room = tud_cdc_write_available(); if (!room) return; }
        uint32_t w = (uint32_t)(n - at) < room ? (uint32_t)(n - at) : room;
        tud_cdc_write(b + at, w); at += (int)w;
    }
    tud_cdc_write_flush();
}

static uint32_t stack_free(void)
{
    const volatile uint8_t *p = (const volatile uint8_t *)((uintptr_t)&_ebss + 4); uint32_t n = 0;
    while ((uintptr_t)p < __get_MSP() - 64 && *p == 0xA5) { p++; n++; }
    return n;
}
void modem_paint_stack(void)
{
    volatile uint8_t *p = (volatile uint8_t *)((uintptr_t)&_ebss + 4); volatile uint8_t *e = (volatile uint8_t *)(__get_MSP() - 64);
    while (p < e) *p++ = 0xA5;
}

static void info(void)
{
    uint32_t id = *(volatile uint32_t *)0xE0042000u, *u = (uint32_t *)UID_BASE;
    out("FW %s %s %s %s\r\n", FW_VERSION, FW_VARIANT, __DATE__, __TIME__);
    out("IDCODE %08lX (dev %03lX rev %04lX)  flash %u KB  uid %08lX%08lX%08lX  sysclk %lu Hz\r\n", (unsigned long)id, (unsigned long)(id & 0xFFF), (unsigned long)(id >> 16),
        (unsigned)*(volatile uint16_t *)0x1FFFF7CCu, (unsigned long)u[2], (unsigned long)u[1], (unsigned long)u[0], (unsigned long)HAL_RCC_GetHCLKFreq());
    out("RAM probe (1=exists): 0x20004000 %lu, 0x20006000 %lu, 0x20008000 %lu, 0x2000A000 %lu, CCM 0x10000000 %lu\r\n",
        (unsigned long)ram_probe_result[0], (unsigned long)ram_probe_result[1], (unsigned long)ram_probe_result[2], (unsigned long)ram_probe_result[3], (unsigned long)ram_probe_result[4]);
    out("stack free %lu B, rx overruns %lu\r\n", (unsigned long)stack_free(), (unsigned long)audio_rx_overruns());
#ifndef FW_DIAG
    out("radio serial: host->radio %lu B, radio->host %lu B, dropped (PTT on) %lu, uart errors %lu\r\n", (unsigned long)radio_stat(0), (unsigned long)radio_stat(1), (unsigned long)radio_stat(2), (unsigned long)radio_stat(3));
#endif
}

#ifdef FW_DIAG
void modem_init(void) { }
void modem_task(void)
{
    while (tud_cdc_available()) { int c = tud_cdc_read_char(); if (c == 'I' || c == 'i') info(); else if (c == '?') out("DIAG firmware: send I for chip info\r\n"); }
}
#else

#define BLK 256
static sdtmf_stream_t ST;
static sdtmf_rx_t RX;
static int baud = 300, comp = 1, lvl_on;
static uint32_t frames_rx;
static int rssi_wait; static uint32_t rssi_t0;
static int16_t blk[BLK];
#define DWT_CYC (DWT->CYCCNT)

static void print_frame(const sdtmf_rx_t *rx, const char *tag)
{
    char t[SDTMF_MAX_CHARS + 1]; int n = rx->n;
    for (int i = 0; i < n; i++) t[i] = (rx->text[i] >= 32 && rx->text[i] < 127) ? rx->text[i] : '.';
    t[n] = 0;
    out("%s seq=%u type=%u t=%u n=%d fixed=%d lane=%d: %s\r\n", tag, rx->seq, rx->type, rx->t, n, rx->corrected, rx->offset, t);
}

/* ---------------- audio capture (A<seconds>, 1-10; A0 stops): streams the radio audio to the host as hex text so it can be recorded and decoded offline ----------------
 * 48 kHz samples are averaged in threes = 16 kHz, 16-bit. One line per 64 samples: "A<seq> <256 hex chars>". A line that does not fit in the USB buffer is dropped (the seq gap shows it).
 * It only copies samples the decoder is already reading; nothing is transmitted. */
static uint32_t cap_left, cap_seq, cap_drop; static int32_t cap_acc; static int cap_k, cap_nb; static int16_t cap_buf[64];
static void cap_emit(void)
{
    static const char hx[] = "0123456789abcdef"; char ln[300]; int n = snprintf(ln, 16, "A%lu ", (unsigned long)cap_seq);
    for (int i = 0; i < cap_nb; i++) { uint16_t v = (uint16_t)cap_buf[i]; ln[n++] = hx[v >> 12]; ln[n++] = hx[(v >> 8) & 15]; ln[n++] = hx[(v >> 4) & 15]; ln[n++] = hx[v & 15]; }
    ln[n++] = '\r'; ln[n++] = '\n';
    cap_seq++; cap_nb = 0;
    if (!tud_cdc_connected() || tud_cdc_write_available() < (uint32_t)n) { cap_drop++; return; }
    tud_cdc_write(ln, (uint32_t)n); tud_cdc_write_flush();
}
static void cap_feed(const int16_t *x, uint32_t n)
{
    for (uint32_t i = 0; i < n && cap_left; i++, cap_left--) {
        cap_acc += x[i];
        if (++cap_k == 3) { cap_buf[cap_nb++] = (int16_t)(cap_acc / 3); cap_acc = 0; cap_k = 0; if (cap_nb == 64) cap_emit(); }
    }
    if (!cap_left) { if (cap_nb) cap_emit(); out("CAP end lines=%lu dropped=%lu\r\n", (unsigned long)cap_seq, (unsigned long)cap_drop); }
}

/* ---------------- self test: generated audio (tones + white noise) through the receiver, timed on the real chip ---------------- */
static uint32_t rnd = 1;
static float noise(void)
{
    float s = 0.0f;
    for (int i = 0; i < 4; i++) { rnd ^= rnd << 13; rnd ^= rnd >> 17; rnd ^= rnd << 5; s += (float)(rnd >> 8) * (1.0f / 16777216.0f) - 0.5f; }
    return s * 1.7320508f;
}
static void selftest_case(const char *name, float sigma, int tones, int t, int nframes)
{
    static uint8_t sym[SDTMF_MAX_SYMS]; static char text[SDTMF_MAX_CHARS + 1]; static float f[BLK];
    for (int i = 0; i < SDTMF_MAX_CHARS; i++) text[i] = "CQ CQ CQ DE TEST "[i % 17];
    sdtmf_tx_t tx; int ns = sdtmf_frame(text, SDTMF_MAX_CHARS, 0, 0, t, sym);
    sdtmf_stream_init(&ST, 300, 1); rnd = 12345;
    int frame = 0, silent = 1000, ok = 0; uint32_t worst = 0, lag = 0, maxlag = 0, blocks = 0; uint64_t busy = 0;
    sdtmf_tx_start(&tx, sym, ns, 300);
    while (frame < nframes) {
        int w = 0;
        while (w < BLK) {
            if (silent) { f[w++] = 0.0f; silent--; continue; }
            int k = sdtmf_tx_samples(&tx, f + w, BLK - w); w += k;
            if (!k) { frame++; silent = 1000; sdtmf_tx_start(&tx, sym, ns, 300); }
        }
        for (int i = 0; i < BLK; i++) {
            float v = ((tones ? f[i] : 0.0f) + sigma * noise()) * 8000.0f;
            blk[i] = (int16_t)(v > 32767.0f ? 32767.0f : v < -32768.0f ? -32768.0f : v);
        }
        uint32_t c0 = DWT_CYC;
        for (int at = 0; at < BLK;) {
            sdtmf_rx_t rx; int used = 0;
            if (sdtmf_stream_push_s16(&ST, blk + at, BLK - at, &rx, &used) && !strcmp(rx.text, text)) ok++;
            at += used;
        }
        uint32_t d = DWT_CYC - c0, us = d / 72u;
        busy += d; if (d > worst) worst = d;
        lag = lag + us > 5333u ? lag + us - 5333u : 0; if (lag > maxlag) maxlag = lag;
        blocks++; app_service();
    }
    uint32_t pct10 = (uint32_t)(busy * 1000u / ((uint64_t)blocks * 5333u * 72u));
    out("ST %s t=%d: decoded %d/%d, load %lu.%lu%%, worst block %lu us (%lu cycles), max lag %lu us (ring holds 42666)\r\n", name, t, ok, tones ? nframes : 0,
        (unsigned long)(pct10 / 10), (unsigned long)(pct10 % 10), (unsigned long)(worst / 72u), (unsigned long)worst, (unsigned long)maxlag);
}
static void selftest(void)
{
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk; DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    out("SELFTEST (generated audio, nothing is transmitted; the audio interrupts keep running)\r\n");
    selftest_case("clean     ", 0.0f, 1, 1, 6); selftest_case("noise 0.35", 0.35f, 1, 1, 6);
    selftest_case("noise 0.50", 0.50f, 1, 2, 6); selftest_case("noise only", 0.50f, 0, 1, 6);
    sdtmf_stream_init(&ST, baud, comp);
    while (audio_rx_read(blk, BLK)) { }
    out("SELFTEST done\r\n");
}

/* ---------------- transmit (only in the TX build) ---------------- */
#ifdef AIOC_ALLOW_TX
#define MAX_FRAMES 8
static char mycall[12] = "NOCALL";   /* not a valid callsign: nothing is sent until K<call> sets yours */
static struct { int state, ns, lead, tail, gap, nfr, idx, blen, req, clears, nclr; sdtmf_tx_t tx; uint8_t sym[SDTMF_MAX_SYMS];
                char dst[12]; char body[MAX_FRAMES * SDTMF_MAX_CHARS + 8]; uint32_t t_next, t_req, t_end; } T;
static int gap_ms = 100;                 /* quiet time between frames of one transmission, still keyed (G<ms>, 50-1000) */
static int lead_ms = 600;                /* carrier-only time after PTT before the tones start (T<ms>, 100-2000): radio key-up + the receiver squelch opening */
static int txlevel = 20; static uint8_t txseq; static int lbt_on = 1; static unsigned lbt_thr = 220;
static int nosig;                        /* 1 = the message in T has no end signature (N command) */
static int dry = 1;                      /* 1 = run the whole sequence but never assert PTT (default after every reset); D0 = really transmit */
static const char *why = "none"; static uint32_t tx_t0, tx_nsamp;
enum { TX_IDLE, TX_LBT, TX_LEAD, TX_TONES, TX_GAP, TX_TAIL };
#define LBT_CLEARS 3            /* consecutive valid clear readings needed */
#define LBT_MAX_MS 15000        /* give up after this long */
static void tx_abort(void) { ptt_off(); audio_tx_active(0); T.state = TX_IDLE; }
static void tx_abort_why(const char *w) { why = w; tx_abort(); }
static int frame_make(void)
{
    char f[SDTMF_MAX_CHARS + 1];
    int n = addr_make_ex(T.dst, mycall, T.body, T.blen, T.idx, f, !nosig);
    if (n <= 0) return -1;
    T.ns = sdtmf_frame(f, n, txseq++, 0, 1, T.sym);
    if (T.ns < 0 || sdtmf_tx_start(&T.tx, T.sym, T.ns, baud) < 0) return -1;
    return 0;
}
static void key_up(void)
{
    if (radio_tx_busy()) { T.state = TX_IDLE; out("ERR radio serial busy\r\n"); return; }
    if (frame_make() < 0) { T.state = TX_IDLE; out("ERR frame\r\n"); return; }
    T.lead = lead_ms * 48; T.tail = 4800; T.state = TX_LEAD; audio_tx_active(1); why = "running"; tx_t0 = HAL_GetTick(); tx_nsamp = 0;
    if (!dry) { ptt_on(); if (!ptt_is_on()) { audio_tx_active(0); T.state = TX_IDLE; out("ERR PTT refused\r\n"); return; } }
    out("TX start%s: %d frame(s) to %s from %s at %d baud, level %d%%, %d symbols in frame 1%s\r\n", dry ? " (DRY RUN, PTT not asserted)" : "", T.nfr, T.dst, mycall, baud, txlevel, T.ns, nosig ? ", no end signature" : "");
}
/* M<dst> <text>: addressed message. Everything is checked before anything is keyed; listen-before-talk then asks the radio for its RSSI. */
static void msg_begin(char *arg)
{
    if (T.state != TX_IDLE || rssi_wait) { out("ERR busy\r\n"); return; }
    while (*arg == ' ') arg++;
    rnd ^= (HAL_GetTick() << 8) ^ (uint32_t)*(volatile uint32_t *)UID_BASE ^ 0x9E3779B9u; if (!rnd) rnd = 1;      /* different back-off sequence per unit and per message */
    if (!addr_valid_call(mycall)) { out("ERR set a valid callsign first: K<call>\r\n"); return; }
    char *sp = strchr(arg, ' '); int blen;
    if (sp) { *sp = 0; blen = (int)strlen(sp + 1); } else blen = 0;
    if (strlen(arg) > 11) { out("ERR bad destination\r\n"); return; }
    strcpy(T.dst, arg); addr_upper(T.dst);
    if (!addr_valid_dst(T.dst)) { out("ERR bad destination (callsign, CQ or ALL)\r\n"); return; }
    if (blen > (int)sizeof T.body - 8) { out("ERR text too long\r\n"); return; }
    if (blen) memcpy(T.body, sp + 1, (size_t)blen);
    T.body[blen] = 0; T.blen = blen;
    if (addr_clean(T.body, blen) < 0) { out("ERR text must be printable ASCII\r\n"); return; }
    T.nfr = addr_frame_count(T.dst, mycall, blen);
    if (T.nfr < 1 || T.nfr > MAX_FRAMES) { out("ERR message needs %d frames, max %d\r\n", T.nfr, MAX_FRAMES); return; }
    if ((int)(T.nfr * (292 * 1000 / baud + gap_ms) + lead_ms + 350) > PTT_MAX_SECONDS * 1000 - 1000) { out("ERR too long for the %d s PTT limit at %d baud\r\n", PTT_MAX_SECONDS, baud); return; }
    T.idx = 0; T.req = 0; T.clears = 0; T.nclr = 0;
    if (!lbt_on) { out("WARNING listen-before-talk is OFF\r\n"); key_up(); return; }
    T.state = TX_LBT; T.t_next = HAL_GetTick(); T.t_end = T.t_next + LBT_MAX_MS;
    out("listen before talk: threshold %u, need %d clear readings\r\n", lbt_thr, LBT_CLEARS);
}
static void lbt_task(void)
{
    uint32_t now = HAL_GetTick(); uint16_t r; uint8_t nz, gl;
    if ((int32_t)(now - T.t_end) >= 0) { T.state = TX_IDLE; out("ERR channel busy, or the radio gave no valid RSSI, not transmitting\r\n"); return; }
    if (T.req) {
        if (radio_rssi_get(&r, &nz, &gl)) {
            T.req = 0;
            if (r == 0 && nz == 127 && gl == 255) { T.t_next = now + 80; return; }                      /* radio has no measurement (receiver asleep): ask again */
            if (r > lbt_thr) { T.clears = 0; rnd ^= rnd << 13; rnd ^= rnd >> 17; rnd ^= rnd << 5; T.t_next = now + 300 + rnd % 700; out("busy (RSSI %u > %u), waiting\r\n", r, lbt_thr); return; }
            if (++T.clears >= LBT_CLEARS) { out("channel clear (RSSI %u)\r\n", r); key_up(); return; }
            T.t_next = now + 120;
        } else if ((int32_t)(now - T.t_req) > 300) { T.req = 0; T.t_next = now + 100; }
        return;
    }
    if ((int32_t)(now - T.t_next) < 0) return;
    if (radio_rssi_request() == 0) { T.req = 1; T.t_req = now; } else T.t_next = now + 50;
}
static void tx_task(void)
{
    if (T.state == TX_IDLE) return;
    if (!tud_cdc_connected()) { tx_abort_why("host disconnected (DTR low)"); return; }          /* host gone: stop */
    if (T.state == TX_LBT) { lbt_task(); return; }
    int16_t b[64]; float f[64];
    while (T.state != TX_IDLE && audio_tx_space() >= 64) {
        int k = 0;
        if (T.state == TX_LEAD) { memset(b, 0, sizeof b); k = 64; T.lead -= 64; if (T.lead <= 0) T.state = TX_TONES; }
        else if (T.state == TX_TONES) {
            k = sdtmf_tx_samples(&T.tx, f, 64);
            tx_nsamp += (uint32_t)k;
            for (int i = 0; i < k; i++) b[i] = (int16_t)(f[i] * (32767.0f * (float)txlevel / 100.0f));
            if (k < 64) {
                for (int i = k; i < 64; i++) b[i] = 0;
                k = 64;
                out("TX frame %d/%d sent, %lu ms, %lu samples\r\n", T.idx + 1, T.nfr, (unsigned long)(HAL_GetTick() - tx_t0), (unsigned long)tx_nsamp);
                if (T.idx + 1 < T.nfr) { T.idx++; if (frame_make() < 0) { tx_abort_why("frame build failed"); out("ERR frame\r\n"); return; } T.gap = gap_ms * 48; T.state = TX_GAP; }
                else T.state = TX_TAIL;
            }
        } else if (T.state == TX_GAP) { memset(b, 0, sizeof b); k = 64; T.gap -= 64; if (T.gap <= 0) T.state = TX_TONES; }
        else { memset(b, 0, sizeof b); k = 64; T.tail -= 64; if (T.tail <= 0) { audio_tx_write(b, (uint32_t)k); T.state = TX_IDLE; break; } }
        audio_tx_write(b, (uint32_t)k);
    }
    if (T.state == TX_IDLE) { while (audio_tx_space() < TX_RING - 8) app_service(); ptt_off(); audio_tx_active(0); why = "done"; out("TX done, %lu ms, DAC underruns %lu\r\n", (unsigned long)(HAL_GetTick() - tx_t0), (unsigned long)audio_tx_underruns()); }
}
#endif

/* RSSI query for the R command (both builds): non-blocking, answered from modem_task */
static void rssi_poll(void)
{
    uint16_t r; uint8_t nz, gl;
    if (!rssi_wait) return;
    if (radio_rssi_get(&r, &nz, &gl)) { rssi_wait = 0; out("RSSI %u noise %u glitch %u%s\r\n", r, nz, gl, (r == 0 && nz == 127 && gl == 255) ? "  (no measurement: radio receiver asleep?)" : ""); }
    else if (HAL_GetTick() - rssi_t0 > 500) { rssi_wait = 0; out("ERR no RSSI reply from the radio\r\n"); }
}

/* ---------------- commands, receive loop ---------------- */
static void command(char *l)
{
    switch (l[0]) {
    case '?': out("? help | I info | W radio uart registers | S selftest | L0/L1 levels | B75/150/300 | C0/C1 comp"
#ifdef AIOC_ALLOW_TX
                  " | K<call> | M<dst> <text> send | N<dst> <text> send without end signature | D0/D1 dry run | U status | Q0/Q1 listen-before-talk | H<n> busy threshold | V<1-100> level | X abort"
#endif
                  "\r\n"); break;
    case 'I': case 'i': info(); break;
    case 'A': case 'a': { int v = atoi(l + 1); if (v == 0) { cap_left = 0; out("CAP stopped\r\n"); } else if (v >= 1 && v <= 10) { cap_seq = cap_drop = 0; cap_acc = 0; cap_k = cap_nb = 0; cap_left = (uint32_t)v * 48000u; out("CAP start %d s, 16000 Hz 16-bit, lines A<seq> <hex>\r\n", v); } else out("ERR capture 1-10 s (A0 stops)\r\n"); } break;
    case 'S': case 's': selftest(); break;
    case 'W': case 'w': {
        radio_regs_t n; radio_regs_now(&n); const radio_regs_t *b0 = radio_regs_boot(0), *b1 = radio_regs_boot(1);
        out("USART1/clock registers: sysclk pclk2 CR1 CR2 CR3 BRR ISR | RCC_CFGR3 GPIOA_MODER PUPDR AFRH | USART1_IRQ_pending\r\n");
        const radio_regs_t *a[3] = { b0, b1, &n }; const char *nm[3] = { "init ", "1.5 s", "now  " };
        for (int i = 0; i < 3; i++)
            out("%s %lu %lu %08lX %08lX %08lX %lu %08lX | %08lX %08lX %08lX %08lX | %lu\r\n", nm[i], (unsigned long)a[i]->sysclk, (unsigned long)a[i]->pclk2, (unsigned long)a[i]->cr1, (unsigned long)a[i]->cr2,
                (unsigned long)a[i]->cr3, (unsigned long)a[i]->brr, (unsigned long)a[i]->isr, (unsigned long)a[i]->cfgr3, (unsigned long)a[i]->moder, (unsigned long)a[i]->pupdr, (unsigned long)a[i]->afrh, (unsigned long)a[i]->rxne_irq_pending);
    } break;
    case 'R': case 'r':
#ifdef AIOC_ALLOW_TX
        if (T.state != TX_IDLE) { out("ERR busy\r\n"); break; }
#endif
        if (radio_rssi_request() == 0) { rssi_wait = 1; rssi_t0 = HAL_GetTick(); } else out("ERR radio port busy\r\n");
        break;
    case 'L': case 'l': lvl_on = l[1] == '1'; out("levels %s\r\n", lvl_on ? "on" : "off"); break;
    case 'B': case 'b': { int v = atoi(l + 1); if (v == 75 || v == 150 || v == 300) { baud = v; sdtmf_stream_init(&ST, baud, comp); out("baud %d\r\n", baud); } else out("ERR baud\r\n"); } break;
    case 'C': case 'c': comp = l[1] == '1'; sdtmf_stream_init(&ST, baud, comp); out("comp %d\r\n", comp); break;
#ifdef AIOC_ALLOW_TX
    case 'V': case 'v': { int v = atoi(l + 1); if (v >= 1 && v <= 100) { txlevel = v; out("level %d%%\r\n", v); } else out("ERR level\r\n"); } break;
    case 'K': case 'k': {
        if (l[1]) { char c[12]; if (strlen(l + 1) > 11) { out("ERR bad callsign\r\n"); break; } strcpy(c, l + 1); addr_upper(c); if (addr_valid_call(c)) { strcpy(mycall, c); } else { out("ERR bad callsign\r\n"); break; } }
        out("callsign %s\r\n", mycall);
    } break;
    case 'M': case 'm': nosig = 0; msg_begin(l + 1); break;
    case 'N': case 'n': nosig = 1; msg_begin(l + 1); break;
    case 'D': case 'd': dry = l[1] != '0'; out("dry run %s\r\n", dry ? "ON (PTT never asserted)" : "OFF: the next M really transmits"); break;
    case 'U': case 'u': out("TX state %d idx %d/%d why=%s dry=%d ptt=%d radio_busy=%d ring_space=%lu underruns=%lu\r\n", T.state, T.idx, T.nfr, why, dry, ptt_is_on(), radio_tx_busy(), (unsigned long)audio_tx_space(), (unsigned long)audio_tx_underruns()); break;
    case 'Q': case 'q': lbt_on = l[1] != '0'; out("listen-before-talk %s\r\n", lbt_on ? "on" : "OFF"); break;
    case 'H': case 'h': { if (l[1]) { int v = atoi(l + 1); if (v >= 1 && v <= 511) lbt_thr = (unsigned)v; else { out("ERR threshold 1-511\r\n"); break; } } out("busy threshold %u (RSSI above this = busy)\r\n", lbt_thr); } break;
    case 'G': case 'g': { if (l[1]) { int v = atoi(l + 1); if (v >= 50 && v <= 1000) gap_ms = v; else { out("ERR gap 50-1000 ms\r\n"); break; } } out("gap between frames %d ms\r\n", gap_ms); } break;
    case 'T': case 't': { if (l[1]) { int v = atoi(l + 1); if (v >= 100 && v <= 2000) lead_ms = v; else { out("ERR key-up lead 100-2000 ms\r\n"); break; } } out("key-up lead %d ms\r\n", lead_ms); } break;
    case 'X': case 'x': tx_abort(); out("TX aborted\r\n"); break;
#else
    case 'D': case 'd': case 'U': case 'u': case 'K': case 'k': case 'M': case 'm': case 'N': case 'n': case 'Q': case 'q': case 'H': case 'h': case 'V': case 'v': case 'T': case 't': case 'G': case 'g': case 'X': case 'x': out("ERR transmit is not in this build\r\n"); break;
#endif
    default: if (l[0]) out("ERR ? for help\r\n");
    }
}

void modem_init(void) { sdtmf_rs_init(); sdtmf_stream_init(&ST, baud, comp); CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk; DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk; }

void modem_task(void)
{
#ifdef AIOC_ALLOW_TX
    static char line[1000]; static int n;      /* holds M + dst + space + 8 frames of text (about 950 characters) */
#else
    static char line[96]; static int n;
#endif
    static int over;                           /* a line longer than the buffer is REJECTED, never silently cut short */
    while (tud_cdc_available()) {
        int c = tud_cdc_read_char();
        if (c == '\r' || c == '\n') {
            if (over) out("ERR command line too long (max %d characters), nothing done\r\n", (int)sizeof line - 1);
            else { line[n] = 0; if (n) command(line); }
            n = 0; over = 0;
        }
        else if (n < (int)sizeof line - 1) line[n++] = (char)c;
        else over = 1;
    }
    static int64_t sq; static int32_t sum, pk; static uint32_t cnt;
    uint32_t got = audio_rx_read(blk, BLK);
    if (got) {
        for (uint32_t i = 0; i < got; i++) { int32_t v = blk[i]; sum += v; sq += (int64_t)v * v; int32_t a = v < 0 ? -v : v; if (a > pk) pk = a; }
        cnt += got;
        if (cap_left) cap_feed(blk, got);
#ifdef AIOC_ALLOW_TX
        static int was_tx;
        int txing = T.state >= TX_LEAD;                  /* keying or sending: do not decode our own audio (a decode block takes up to 18 ms and starved the DAC ring) */
        if (was_tx && !txing) sdtmf_stream_init(&ST, baud, comp);         /* drop any half-heard frame from before/during our own transmission */
        was_tx = txing;
        if (!txing)
#endif
        for (int at = 0; at < (int)got;) {
            int used = 0;
            if (sdtmf_stream_push_s16(&ST, blk + at, (int)got - at, &RX, &used)) { frames_rx++; led_rx_flash(); print_frame(&RX, "RX"); }
            at += used;
        }
        if (cnt >= 48000) {
            if (lvl_on) {
                int32_t dc = sum / (int32_t)cnt; int64_t var = sq / (int64_t)cnt - (int64_t)dc * dc; int32_t rms = 0;
                while ((int64_t)rms * rms < var) rms++;
                out("LVL dc=%ld rms=%ld peak=%ld (of 32768)\r\n", (long)dc, (long)rms, (long)pk);
            }
            sum = 0; sq = 0; pk = 0; cnt = 0;
        }
    }
    rssi_poll();
#ifdef AIOC_ALLOW_TX
    tx_task();
#endif
}
#endif
