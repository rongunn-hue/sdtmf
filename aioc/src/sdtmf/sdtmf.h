/* SDTMF-300/150/75 modem core, portable C (no malloc, no OS, float32). Experimental: follows the Rev 0.5 framing plus the
 * experimental GF(256) Reed-Solomon payload FEC of ref_modem/RS_DESIGN.md. NOT a released standard. 48 kHz audio only.
 * Reference implementation to match: python/sdtmf05.py, rs256.py, rsfec.py, comp.py. */
#ifndef SDTMF_H
#define SDTMF_H
#include <stdint.h>

#define SDTMF_FS        48000
#define SDTMF_MAX_CHARS 128
#define SDTMF_MAX_PAR   16         /* parity bytes supported by the RS code (experimental profiles use 2 and 4) */
#define SDTMF_MAX_SYMS  300        /* >= 292 (largest Rev 0.5 frame) */
#define SDTMF_MAX_WIN   400        /* detector windows buffered per start offset (receive buffer <= 400 symbols) */

uint8_t  sdtmf_crc8(const uint8_t *d, int n);     /* CRC-8/SMBUS, check 0xF4 */
uint16_t sdtmf_crc16(const uint8_t *d, int n);    /* CRC-16/CCITT-FALSE, check 0x29B1 */
int      sdtmf_pack7(const char *s, int n, uint8_t *out);                 /* returns byte count */
int      sdtmf_unpack7(const uint8_t *p, int m, int n, char *out);        /* 0 ok, -1 bad padding/length */

/* Reed-Solomon over GF(256), poly 0x11D, alpha=2, roots alpha^0..alpha^(nsym-1); codeword = msg || parity. */
void sdtmf_rs_init(void);
void sdtmf_rs_encode(const uint8_t *msg, int k, int nsym, uint8_t *parity);
/* in-place; era[] = byte indices into cw (0 = first byte). returns corrected-position count (>=0) or -1. */
int  sdtmf_rs_decode(uint8_t *cw, int n, int nsym, const uint8_t *era, int ne);

/* Frame: text (ASCII < 128, n <= 128) -> symbols (0..15). t = RS strength 0,1,2 (0, 2t... parity bytes = 2t). Returns symbol count or -1. */
int sdtmf_frame(const char *text, int n, uint8_t seq, uint8_t type, int t, uint8_t *sym);

/* Transmit: streaming tone generator, continuous phase per oscillator. baud 75, 150 or 300. gain 0.4 per tone (peak 0.8). */
typedef struct { const uint8_t *sym; int nsym, sps, idx, pos; uint32_t acc_l, acc_h; uint32_t inc_l[4], inc_h[4]; } sdtmf_tx_t;
int  sdtmf_tx_start(sdtmf_tx_t *tx, const uint8_t *sym, int nsym, int baud);
int  sdtmf_tx_samples(sdtmf_tx_t *tx, float *out, int n);      /* returns samples written (0 when the frame is finished) */

/* Receive (buffered reference receiver): tries 8 start offsets, CRC accept. comp=1: quadratic preamble-assisted compensation (Bq); 0: plain (A). */
typedef struct { char text[SDTMF_MAX_CHARS + 1]; int n; uint8_t seq, type, t; int corrected; int stage; int offset; uint32_t pos; } sdtmf_rx_t;
int  sdtmf_rx_buffer(const float *x, int nsamp, int baud, int comp, sdtmf_rx_t *res);   /* 1 = frame decoded */

/* Streaming receiver: feed samples as they arrive, any block size, no sample history kept beyond 8 sub-blocks.
 * 8 parallel symbol-grid "lanes" (1/8-symbol spacing) share one set of per-sub-block tone sums. Each lane watches for the
 * 20-symbol preamble (gain-independent score), estimates Bq compensation from it, decides symbols on the fly, checks the header,
 * and runs the same staged-RS parse as the buffered receiver. Timing is re-acquired for every frame (gaps need not be symbol-aligned).
 * Static RAM: sizeof(sdtmf_stream_t) (about 21 KB) + 5 KB tables. First lane to pass CRC wins; other lanes are aborted. */
#ifndef SDTMF_LANES
#define SDTMF_LANES 8              /* 8, 4 or 2: symbol grids searched in parallel */
#endif
#define SDTMF_PRE   20
/* Symbol margin (>= 1). Only the order of values below 2.0 is used (erasure choice), so 1/128 steps in a byte are enough. */
#ifdef SDTMF_SMALL
typedef uint8_t sdtmf_mar_t;
static inline sdtmf_mar_t sdtmf_mar_pack(float m) { float q = (m - 1.0f) * 128.0f; return q >= 255.0f ? 255 : q > 0.0f ? (uint8_t)q : 0; }
static inline float sdtmf_mar_val(sdtmf_mar_t q) { return 1.0f + (float)q * (1.0f / 128.0f); }
#else
typedef float sdtmf_mar_t;
static inline sdtmf_mar_t sdtmf_mar_pack(float m) { return m; }
static inline float sdtmf_mar_val(sdtmf_mar_t q) { return q; }
#endif
typedef struct {
    float E[SDTMF_PRE][8]; int head, filled, state, ns, need; float cs, amp[8], s2;
    uint8_t sym[SDTMF_MAX_SYMS]; sdtmf_mar_t mar[SDTMF_MAX_SYMS];
} sdtmf_lane_t;
typedef struct {
    int baud, comp, sps, L, nsub, j;           /* L = samples per sub-block (sps/8); j = sample index inside the sub-block */
    float re[8], im[8];                        /* running local-phase sums for the current sub-block */
    float B[8][8][2];                          /* last 8 completed sub-block sums (ring) [slot][tone][re/im] */
    uint32_t n;                                /* total samples consumed */
    float th;                                  /* preamble trigger threshold on the 20-symbol score (default 12) */
    sdtmf_lane_t lane[SDTMF_LANES];
} sdtmf_stream_t;
int sdtmf_stream_init(sdtmf_stream_t *s, int baud, int comp);          /* 0 ok, -1 bad baud */
/* Consume samples; stops after the sample that completes a frame (returns 1, *used = samples consumed) or after all n (returns 0). */
int sdtmf_stream_push(sdtmf_stream_t *s, const float *x, int n, sdtmf_rx_t *res, int *used);
int sdtmf_stream_push_s16(sdtmf_stream_t *s, const int16_t *x, int n, sdtmf_rx_t *res, int *used);
#endif
