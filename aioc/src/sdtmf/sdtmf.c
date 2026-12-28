/* SDTMF modem core. See sdtmf.h. Portable C, float32 (double only in the once-per-frame channel fit). */
#include "sdtmf.h"
#include <math.h>
#include <string.h>

#define PI_F 3.14159265358979f
static const int LOWF[4]  = {450, 750, 1050, 1350};
static const int HIGHF[4] = {1650, 1950, 2250, 2550};
static const uint8_t ACQ[16] = {0,15,0,15,0,15,0,15,0,15,0,15,0,15,0,15};
static const uint8_t SYNC[4] = {15,10,13,14};

/* ---------------- CRCs, packing ---------------- */
uint8_t sdtmf_crc8(const uint8_t *d, int n)
{
    uint8_t c = 0;
    while (n--) { c ^= *d++; for (int i = 0; i < 8; i++) c = (c & 0x80) ? (uint8_t)((c << 1) ^ 0x07) : (uint8_t)(c << 1); }
    return c;
}
uint16_t sdtmf_crc16(const uint8_t *d, int n)
{
    uint16_t c = 0xFFFF;
    while (n--) { c ^= (uint16_t)(*d++ << 8); for (int i = 0; i < 8; i++) c = (c & 0x8000) ? (uint16_t)((c << 1) ^ 0x1021) : (uint16_t)(c << 1); }
    return c;
}
int sdtmf_pack7(const char *s, int n, uint8_t *out)
{
    int nb = (7 * n + 7) / 8;
    memset(out, 0, (size_t)nb);
    for (int i = 0; i < n; i++)
        for (int b = 0; b < 7; b++)
            if ((s[i] >> (6 - b)) & 1) { int bit = 7 * i + b; out[bit >> 3] |= (uint8_t)(0x80 >> (bit & 7)); }
    return nb;
}
int sdtmf_unpack7(const uint8_t *p, int m, int n, char *out)
{
    if (m != (7 * n + 7) / 8) return -1;
    for (int bit = 7 * n; bit < 8 * m; bit++) if ((p[bit >> 3] >> (7 - (bit & 7))) & 1) return -1;   /* padding must be zero */
    for (int i = 0; i < n; i++) {
        int v = 0;
        for (int b = 0; b < 7; b++) { int bit = 7 * i + b; v = (v << 1) | ((p[bit >> 3] >> (7 - (bit & 7))) & 1); }
        out[i] = (char)v;
    }
    return 0;
}

/* ---------------- GF(256) Reed-Solomon ---------------- */
static uint8_t EXP[512], LOG[256];
static int gf_ready;
void sdtmf_rs_init(void)
{
    if (gf_ready) return;
    int x = 1;
    for (int i = 0; i < 255; i++) { EXP[i] = (uint8_t)x; LOG[x] = (uint8_t)i; x <<= 1; if (x & 256) x ^= 0x11D; }
    for (int i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
    gf_ready = 1;
}
static uint8_t gmul(uint8_t a, uint8_t b) { return (a && b) ? EXP[LOG[a] + LOG[b]] : 0; }
static uint8_t gdiv(uint8_t a, uint8_t b) { return a ? EXP[(LOG[a] + 255 - LOG[b]) % 255] : 0; }   /* b != 0 */
static uint8_t gpow_neg(int pos, int j) { return EXP[(int)(((long)(255 - pos % 255) * j) % 255)]; } /* alpha^(-pos*j) */

void sdtmf_rs_encode(const uint8_t *msg, int k, int nsym, uint8_t *parity)
{
    uint8_t g[SDTMF_MAX_PAR + 1] = {1};
    int glen = 1;
    sdtmf_rs_init();
    if (nsym < 1 || nsym > SDTMF_MAX_PAR) { memset(parity, 0, (size_t)(nsym > 0 ? nsym : 0)); return; }
    for (int i = 0; i < nsym; i++) {                      /* g = prod (x - alpha^i), highest order first */
        uint8_t ng[SDTMF_MAX_PAR + 1] = {0};
        for (int j = 0; j < glen; j++) { ng[j] ^= g[j]; ng[j + 1] ^= gmul(g[j], EXP[i]); }
        glen++; memcpy(g, ng, sizeof g);
    }
    uint8_t rem[SDTMF_MAX_PAR] = {0};
    for (int i = 0; i < k; i++) {                          /* LFSR division */
        uint8_t c = msg[i] ^ rem[0];
        memmove(rem, rem + 1, (size_t)(nsym - 1)); rem[nsym - 1] = 0;
        if (c) for (int j = 0; j < nsym; j++) rem[j] ^= gmul(g[j + 1], c);
    }
    memcpy(parity, rem, (size_t)nsym);
}

static uint8_t peval(const uint8_t *p, int n, uint8_t x) { uint8_t y = 0; for (int i = 0; i < n; i++) y = (uint8_t)(gmul(y, x) ^ p[i]); return y; }

int sdtmf_rs_decode(uint8_t *r, int n, int nsym, const uint8_t *era, int ne)
{
    enum { LN = 2 * SDTMF_MAX_PAR + 4 };
    uint8_t S[SDTMF_MAX_PAR], lam[LN] = {0}, B[LN] = {0}, T[LN], sh[LN], om[SDTMF_MAX_PAR];
    uint8_t er[SDTMF_MAX_PAR];
    int nerr = 0, any = 0;
    sdtmf_rs_init();
    if (n > 255 || n <= nsym || nsym > SDTMF_MAX_PAR || ne > nsym) return -1;
    for (int j = 0; j < nsym; j++) { S[j] = peval(r, n, EXP[j]); any |= S[j]; }
    if (!any) return 0;
    for (int i = 0; i < ne; i++) {                          /* validate, drop duplicates */
        if (era[i] >= n) return -1;
        int dup = 0; for (int j = 0; j < nerr; j++) if (er[j] == era[i]) dup = 1;
        if (!dup) er[nerr++] = era[i];
    }
    ne = nerr;
    lam[0] = 1;                                              /* erasure locator, low order first: prod (1 + X x) */
    for (int e = 0; e < ne; e++) {
        uint8_t X = EXP[n - 1 - er[e]];
        for (int j = LN - 1; j >= 1; j--) lam[j] ^= gmul(lam[j - 1], X);
    }
    memcpy(B, lam, LN);
    int L = ne, m = 1; uint8_t b = 1;
    for (int k = ne; k < nsym; k++) {
        uint8_t d = 0;
        for (int j = 0; j <= L && j < LN && j <= k; j++) d ^= gmul(lam[j], S[k - j]);
        if (!d) { m++; continue; }
        memcpy(T, lam, LN);
        memset(sh, 0, LN);
        for (int j = 0; j + m < LN; j++) sh[j + m] = B[j];
        uint8_t c = gdiv(d, b);
        for (int j = 0; j < LN; j++) lam[j] ^= gmul(c, sh[j]);
        if (2 * L <= k + ne) { memcpy(B, T, LN); L = k + 1 + ne - L; b = d; m = 1; } else m++;
    }
    int deg = LN - 1; while (deg > 0 && lam[deg] == 0) deg--;
    int locs[SDTMF_MAX_PAR + 1], nl = 0;
    for (int i = 0; i < n; i++) {
        int pos = n - 1 - i; uint8_t v = 0;
        for (int j = 0; j <= deg; j++) v ^= gmul(lam[j], gpow_neg(pos, j));
        if (!v) { if (nl >= SDTMF_MAX_PAR + 1) return -1; locs[nl++] = i; }
    }
    if (nl != deg || deg < ne) return -1;
    for (int e = 0; e < ne; e++) { int f = 0; for (int j = 0; j < nl; j++) if (locs[j] == er[e]) f = 1; if (!f) return -1; }
    for (int i = 0; i < nsym; i++) { uint8_t v = 0; for (int j = 0; j <= i && j <= deg; j++) v ^= gmul(lam[j], S[i - j]); om[i] = v; }
    for (int q = 0; q < nl; q++) {
        int pos = n - 1 - locs[q]; uint8_t num = 0, den = 0;
        for (int j = 0; j < nsym; j++) num ^= gmul(om[j], gpow_neg(pos, j));
        for (int j = 1; j <= deg; j += 2) den ^= gmul(lam[j], gpow_neg(pos, j - 1));
        if (!den) return -1;
        r[locs[q]] ^= gmul(EXP[pos % 255], gdiv(num, den));
    }
    for (int j = 0; j < nsym; j++) if (peval(r, n, EXP[j])) return -1;
    return nl;
}

/* ---------------- framer ---------------- */
static int put_nibbles(uint8_t *sym, int at, const uint8_t *b, int n)
{
    for (int i = 0; i < n; i++) { sym[at++] = b[i] >> 4; sym[at++] = b[i] & 15; }
    return at;
}
int sdtmf_frame(const char *text, int n, uint8_t seq, uint8_t type, int t, uint8_t *sym)
{
    uint8_t pay[SDTMF_MAX_CHARS], body[5 + SDTMF_MAX_CHARS], cw[SDTMF_MAX_CHARS + 2 + SDTMF_MAX_PAR], hdr[6];
    int comp = 0, m;
    if (n < 0 || n > SDTMF_MAX_CHARS || t < 0 || t > 2) return -1;
    for (int i = 0; i < n; i++) if ((uint8_t)text[i] > 127) return -1;
    int pm = n ? sdtmf_pack7(text, n, pay) : 0;
    if (n && pm < n) { comp = 1; m = pm; } else { memcpy(pay, text, (size_t)n); m = n; }   /* packed only if strictly shorter */
    hdr[0] = (uint8_t)(0x10 | (type & 15)); hdr[1] = seq; hdr[2] = (uint8_t)((t << 4) | comp); hdr[3] = (uint8_t)n; hdr[4] = (uint8_t)m;
    hdr[5] = sdtmf_crc8(hdr, 5);
    memcpy(body, hdr, 5); memcpy(body + 5, pay, (size_t)m);
    uint16_t c16 = sdtmf_crc16(body, 5 + m);
    memcpy(cw, pay, (size_t)m); cw[m] = (uint8_t)(c16 >> 8); cw[m + 1] = (uint8_t)c16;
    if (t) sdtmf_rs_encode(cw, m + 2, 2 * t, cw + m + 2);
    int at = 0;
    for (int i = 0; i < 16; i++) sym[at++] = ACQ[i];
    for (int i = 0; i < 4; i++) sym[at++] = SYNC[i];
    at = put_nibbles(sym, at, hdr, 6);
    at = put_nibbles(sym, at, cw, m + 2 + 2 * t);
    return at;
}

/* ---------------- transmitter ---------------- */
static float sin_acc(uint32_t acc) { return sinf((float)(acc >> 8) * (2.0f * PI_F / 16777216.0f)); }
int sdtmf_tx_start(sdtmf_tx_t *tx, const uint8_t *sym, int nsym, int baud)
{
    if (baud != 75 && baud != 150 && baud != 300) return -1;
    tx->sym = sym; tx->nsym = nsym; tx->sps = SDTMF_FS / baud; tx->idx = 0; tx->pos = 0; tx->acc_l = tx->acc_h = 0;
    for (int i = 0; i < 4; i++) {
        tx->inc_l[i] = (uint32_t)((4294967296.0 * LOWF[i]) / SDTMF_FS + 0.5);
        tx->inc_h[i] = (uint32_t)((4294967296.0 * HIGHF[i]) / SDTMF_FS + 0.5);
    }
    return 0;
}
int sdtmf_tx_samples(sdtmf_tx_t *tx, float *out, int n)
{
    int w = 0;
    while (w < n && tx->idx < tx->nsym) {
        uint8_t s = tx->sym[tx->idx];
        out[w++] = 0.4f * (sin_acc(tx->acc_l) + sin_acc(tx->acc_h));
        tx->acc_l += tx->inc_l[s >> 2]; tx->acc_h += tx->inc_h[s & 3];
        if (++tx->pos == tx->sps) { tx->pos = 0; tx->idx++; }
    }
    return w;
}

/* ---------------- receiver ---------------- */
static float E[SDTMF_MAX_WIN][8];          /* tone energies per window at the current offset */
static uint8_t SYM[SDTMF_MAX_WIN];
static sdtmf_mar_t MAR[SDTMF_MAX_WIN];

static int energies(const float *x, int nsamp, int off, int sps)
{
    int k = (nsamp - off) / sps;
    if (k > SDTMF_MAX_WIN) k = SDTMF_MAX_WIN;
    float cw[8], sw[8];
    for (int t = 0; t < 8; t++) { float w = 2.0f * PI_F * (float)(t < 4 ? LOWF[t] : HIGHF[t - 4]) / (float)SDTMF_FS; cw[t] = cosf(w); sw[t] = sinf(w); }
    for (int i = 0; i < k; i++) {
        const float *p = x + off + i * sps;
        for (int t = 0; t < 8; t++) {
            float re = 1.0f, im = 0.0f, ar = 0.0f, ai = 0.0f;
            for (int j = 0; j < sps; j++) {
                float v = p[j];
                ar += v * re; ai += v * im;
                float nr = re * cw[t] + im * sw[t];
                im = im * cw[t] - re * sw[t]; re = nr;
            }
            E[i][t] = ar * ar + ai * ai;
        }
    }
    return k;
}

static int pre_sym(int j) { return j < 16 ? ACQ[j] : SYNC[j - 16]; }

static int locate(int k)
{
    int n = 20, best = 0; float bs = -1.0f;
    for (int i = 0; i + n <= k; i++) {
        float sc = 0.0f;
        for (int j = 0; j < n; j++) {
            int s = pre_sym(j);
            float tot = 0.0f; for (int t = 0; t < 8; t++) tot += E[i + j][t];
            if (tot < 1e-30f) tot = 1e-30f;
            sc += (E[i + j][s >> 2] + E[i + j][4 + (s & 3)]) / tot;
        }
        if (sc > bs) { bs = sc; best = i; }
    }
    return best;
}

#ifdef SDTMF_SMALL
typedef float fit_t;
#define FIT_ABS fabsf
#define FIT_LOG10 log10f
#define FIT_POW powf
#else
typedef double fit_t;
#define FIT_ABS fabs
#define FIT_LOG10 log10
#define FIT_POW pow
#endif
/* weighted quadratic fit (fit_t, once per frame) of dB amplitude vs f/1000 */
static void fit_quad(const fit_t *x, const fit_t *y, const fit_t *w, int n, fit_t *p)
{
    fit_t A[3][4] = {{0}};
    for (int i = 0; i < n; i++) {
        fit_t xp[5] = {1, x[i], x[i] * x[i], x[i] * x[i] * x[i], x[i] * x[i] * x[i] * x[i]};
        for (int r = 0; r < 3; r++) { for (int c = 0; c < 3; c++) A[r][c] += w[i] * xp[r + c]; A[r][3] += w[i] * xp[r] * y[i]; }
    }
    for (int c = 0; c < 3; c++) {
        int piv = c; for (int r = c + 1; r < 3; r++) if (FIT_ABS(A[r][c]) > FIT_ABS(A[piv][c])) piv = r;
        for (int j = 0; j < 4; j++) { fit_t t = A[c][j]; A[c][j] = A[piv][j]; A[piv][j] = t; }
        for (int r = c + 1; r < 3; r++) { fit_t f = A[r][c] / A[c][c]; for (int j = c; j < 4; j++) A[r][j] -= f * A[c][j]; }
    }
    for (int r = 2; r >= 0; r--) { fit_t s = A[r][3]; for (int c = r + 1; c < 3; c++) s -= A[r][c] * p[c]; p[r] = s / A[r][r]; }
}

static void estimate_e(const float (*Ep)[8], float *amp, float *s2out)
{
    float sum[8] = {0}; int cnt[8] = {0}; float nsum = 0.0f; int ncnt = 0;
    for (int j = 0; j < 20; j++) {
        int s = pre_sym(j); int l = s >> 2, h = 4 + (s & 3);
        for (int t = 0; t < 8; t++) {
            if (t == l || t == h) { sum[t] += Ep[j][t]; cnt[t]++; } else { nsum += Ep[j][t]; ncnt++; }
        }
    }
    float s2 = nsum / (float)ncnt; if (s2 < 1e-30f) s2 = 1e-30f;
    float a[8]; float ref = 0.0f; fit_t X[8], Y[8], W[8]; int no = 0;
    for (int t = 0; t < 8; t++) {
        a[t] = 0.0f;
        if (cnt[t]) { float a2 = sum[t] / (float)cnt[t] - s2; if (a2 < 0.02f * s2) a2 = 0.02f * s2; a[t] = sqrtf(a2); if (a[t] > ref) ref = a[t]; }
    }
    for (int t = 0; t < 8; t++) if (cnt[t]) { X[no] = (t < 4 ? LOWF[t] : HIGHF[t - 4]) / (fit_t)1000.0; Y[no] = (fit_t)20.0 * FIT_LOG10((fit_t)a[t] / (fit_t)ref); W[no] = (fit_t)cnt[t]; no++; }
    fit_t p[3]; fit_quad(X, Y, W, no, p);
    fit_t db[8], mx = -(fit_t)1e30;
    for (int t = 0; t < 8; t++) { fit_t f = (t < 4 ? LOWF[t] : HIGHF[t - 4]) / (fit_t)1000.0; db[t] = p[0] + p[1] * f + p[2] * f * f; if (db[t] > mx) mx = db[t]; }
    for (int t = 0; t < 8; t++) { fit_t d = db[t] - mx; if (d > 0) d = 0; if (d < -(fit_t)15.0) d = -(fit_t)15.0; amp[t] = (float)((fit_t)ref * FIT_POW((fit_t)10, d / (fit_t)20)); }
    *s2out = s2;
}

static float logi0(float x)       /* ln I0(x), Abramowitz & Stegun 9.8.1 / 9.8.2 (relative error < 2e-7 in I0) */
{
    float t = x / 3.75f;
    if (t < 1.0f) { float u = t * t; return logf(1.0f + u * (3.5156229f + u * (3.0899424f + u * (1.2067492f + u * (0.2659732f + u * (0.0360768f + u * 0.0045813f)))))); }
    float u = 1.0f / t;
    float s = 0.39894228f + u * (0.01328592f + u * (0.00225319f + u * (-0.00157565f + u * (0.00916281f + u * (-0.02057706f + u * (0.02635537f + u * (-0.01647633f + u * 0.00392377f)))))));
    return x - 0.5f * logf(x) + logf(s);
}

static void decide1(const float *e, int comp, const float *amp, float s2, uint8_t *sym, sdtmf_mar_t *mar)
{
    float en[8], ll[8];
    for (int t = 0; t < 8; t++) {
        if (comp) {
            float x = 2.0f * amp[t] * sqrtf(e[t]) / s2;
            ll[t] = logi0(x) - amp[t] * amp[t] / s2;
            en[t] = e[t] / (amp[t] * amp[t]);
        } else { ll[t] = e[t]; en[t] = e[t]; }
    }
    int bl = 0, bh = 4;
    for (int t = 1; t < 4; t++) if (ll[t] > ll[bl]) bl = t;
    for (int t = 5; t < 8; t++) if (ll[t] > ll[bh]) bh = t;
    float mg[2];
    for (int g = 0; g < 2; g++) {
        float top = 0, sec = 0;
        for (int t = 4 * g; t < 4 * g + 4; t++) { if (en[t] > top) { sec = top; top = en[t]; } else if (en[t] > sec) sec = en[t]; }
        mg[g] = top / (sec > 1e-30f ? sec : 1e-30f);
    }
    *sym = (uint8_t)(4 * bl + (bh - 4));
    *mar = sdtmf_mar_pack(mg[0] < mg[1] ? mg[0] : mg[1]);
}

static void decide(int i0, int k, int comp, const float *amp, float s2)
{
    for (int i = i0; i < k; i++) decide1(E[i], comp, amp, s2, &SYM[i - i0], &MAR[i - i0]);
}

static int parse(const uint8_t *SYM, const sdtmf_mar_t *MAR, int ns, sdtmf_rx_t *res)
{
    static const uint8_t pat[8] = {0, 15, 0, 15, 15, 10, 13, 14};     /* last 4 acquisition symbols + FADE */
    for (int i = 0; i + 8 + 12 <= ns; i++) {
        int ok = 1; for (int j = 0; j < 8; j++) if (SYM[i + j] != pat[j]) { ok = 0; break; }
        if (!ok) continue;
        int j = i + 8; uint8_t hb[6];
        for (int q = 0; q < 6; q++) hb[q] = (uint8_t)((SYM[j + 2 * q] << 4) | SYM[j + 2 * q + 1]);
        if (sdtmf_crc8(hb, 5) != hb[5]) continue;
        int ver = hb[0] >> 4, t = hb[2] >> 4, comp = hb[2] & 15, n = hb[3], m = hb[4];
        if (ver != 1 || t > 2 || comp > 1 || m > n || n > SDTMF_MAX_CHARS) continue;
        if (comp == 0 && m != n) continue;
        if (comp == 1 && m != (7 * n + 7) / 8) continue;
        if (n == 0 && comp != 0) continue;
        int c0 = j + 12, nb = m + 2 + 2 * t;
        if (c0 + 2 * nb > ns) continue;
        uint8_t cw[SDTMF_MAX_CHARS + 2 + SDTMF_MAX_PAR], w[SDTMF_MAX_CHARS + 2 + SDTMF_MAX_PAR];
        float bm[SDTMF_MAX_CHARS + 2 + SDTMF_MAX_PAR];
        for (int q = 0; q < nb; q++) {
            cw[q] = (uint8_t)((SYM[c0 + 2 * q] << 4) | SYM[c0 + 2 * q + 1]);
            float a = sdtmf_mar_val(MAR[c0 + 2 * q]), b2 = sdtmf_mar_val(MAR[c0 + 2 * q + 1]); bm[q] = a < b2 ? a : b2;
        }
        for (int stage = 0; stage < (t ? 2 : 1); stage++) {
            uint8_t era[SDTMF_MAX_PAR]; int ne = 0, corr = 0;
            memcpy(w, cw, (size_t)nb);                       /* always start from the received codeword */
            if (t) {
                if (stage == 1) {                              /* erasures: lowest-margin bytes below 2.0, at most 2t */
                    uint8_t used[SDTMF_MAX_CHARS + 2 + SDTMF_MAX_PAR] = {0};
                    while (ne < 2 * t) {
                        int bi = -1; float bv = 2.0f;
                        for (int q = 0; q < nb; q++) if (!used[q] && bm[q] < bv) { bv = bm[q]; bi = q; }
                        if (bi < 0) break;
                        used[bi] = 1; era[ne++] = (uint8_t)bi;
                    }
                    if (ne == 0) continue;                     /* nothing to erase: identical to stage 0 */
                }
                corr = sdtmf_rs_decode(w, nb, 2 * t, era, ne);
                if (corr < 0) continue;
            }
            uint8_t body[5 + SDTMF_MAX_CHARS];
            memcpy(body, hb, 5); memcpy(body + 5, w, (size_t)m);
            if (sdtmf_crc16(body, 5 + m) != (uint16_t)((w[m] << 8) | w[m + 1])) continue;
            if (comp == 0) memcpy(res->text, w, (size_t)n);
            else if (sdtmf_unpack7(w, m, n, res->text) < 0) continue;
            res->text[n] = 0; res->n = n; res->seq = hb[1]; res->type = hb[0] & 15; res->t = (uint8_t)t;
            res->corrected = corr; res->stage = stage;
            return 1;
        }
    }
    return 0;
}

int sdtmf_rx_buffer(const float *x, int nsamp, int baud, int comp, sdtmf_rx_t *res)
{
    if (baud != 75 && baud != 150 && baud != 300) return 0;
    sdtmf_rs_init();
    int sps = SDTMF_FS / baud;
    for (int off = 0; off < sps; off += sps / 8) {
        int k = energies(x, nsamp, off, sps);
        if (k < 24) continue;
        int i0 = 0; float amp[8] = {1, 1, 1, 1, 1, 1, 1, 1}, s2 = 1.0f;
        if (comp) { i0 = locate(k); estimate_e(E + i0, amp, &s2); }
        decide(i0, k, comp, amp, s2);
        if (parse(SYM, MAR, k - i0, res)) { res->offset = off; return 1; }
    }
    return 0;
}

/* ---------------- streaming receiver ---------------- */
enum { LS_SEARCH = 0, LS_PEND = 1, LS_COMMIT = 2 };
#define SDTMF_HDR_END (SDTMF_PRE + 12)

#ifdef SDTMF_SMALL
#include "sdtmf_tables.h"
#else
static float T_CS[8][SDTMF_FS / 75 / 8];        /* per-tone local cos/sin over one sub-block (max L = 80) */
static float T_SN[8][SDTMF_FS / 75 / 8];
#endif
static float T_RC[8][8], T_RS[8][8];            /* e^{-i w m L}: rotation of sub-block m inside a window */
static int T_L = 0;

static void stream_tables(int L)
{
    if (T_L == L) return;
    for (int t = 0; t < 8; t++) {
        double w = 2.0 * 3.14159265358979323846 * (t < 4 ? LOWF[t] : HIGHF[t - 4]) / (double)SDTMF_FS;
#ifndef SDTMF_SMALL
        for (int j = 0; j < L; j++) { T_CS[t][j] = (float)cos(w * j); T_SN[t][j] = (float)sin(w * j); }
#endif
        for (int m = 0; m < 8; m++) { T_RC[t][m] = (float)cos(w * m * L); T_RS[t][m] = (float)sin(w * m * L); }
    }
    T_L = L;
}

int sdtmf_stream_init(sdtmf_stream_t *s, int baud, int comp)
{
    if (baud != 75 && baud != 150 && baud != 300) return -1;
    sdtmf_rs_init();
    memset(s, 0, sizeof *s);
    s->baud = baud; s->comp = comp; s->sps = SDTMF_FS / baud; s->L = s->sps / 8; s->th = 12.0f;
    stream_tables(s->L);
    return 0;
}

static float lane_score(const sdtmf_lane_t *ln)
{
    float sc = 0.0f;
    for (int j = 0; j < SDTMF_PRE; j++) {
        const float *e = ln->E[(ln->head + 1 + j) % SDTMF_PRE];     /* j = 0 oldest */
        int p = pre_sym(j);
        float tot = 0.0f; for (int t = 0; t < 8; t++) tot += e[t];
        if (tot < 1e-30f) tot = 1e-30f;
        sc += (e[p >> 2] + e[4 + (p & 3)]) / tot;
    }
    return sc;
}

static void lane_snapshot(sdtmf_stream_t *s, sdtmf_lane_t *ln, float score)
{
    float lin[SDTMF_PRE][8];
    for (int j = 0; j < SDTMF_PRE; j++) memcpy(lin[j], ln->E[(ln->head + 1 + j) % SDTMF_PRE], sizeof lin[j]);
    for (int t = 0; t < 8; t++) ln->amp[t] = 1.0f;
    ln->s2 = 1.0f;
    if (s->comp) estimate_e((const float (*)[8])lin, ln->amp, &ln->s2);
    for (int j = 0; j < SDTMF_PRE; j++) decide1(lin[j], s->comp, ln->amp, ln->s2, &ln->sym[j], &ln->mar[j]);
    ln->ns = SDTMF_PRE; ln->cs = score; ln->state = LS_PEND; ln->need = 0;
}

/* one new symbol window for a lane; returns 1 if it decoded a frame */
static int lane_step(sdtmf_stream_t *s, sdtmf_lane_t *ln, const float *e, sdtmf_rx_t *res)
{
    ln->head = (ln->head + 1) % SDTMF_PRE;
    memcpy(ln->E[ln->head], e, 8 * sizeof(float));
    if (ln->filled < SDTMF_PRE) ln->filled++;
    if (ln->state == LS_SEARCH) {
        if (ln->filled < SDTMF_PRE) return 0;
        float sc = lane_score(ln);
        if (sc >= s->th) lane_snapshot(s, ln, sc);
        return 0;
    }
    if (ln->state == LS_PEND && ln->filled >= SDTMF_PRE) {         /* a better-aligned preamble ends later: restart from it */
        float sc = lane_score(ln);
        if (sc >= s->th && sc > ln->cs) { lane_snapshot(s, ln, sc); return 0; }
    }
    decide1(e, s->comp, ln->amp, ln->s2, &ln->sym[ln->ns], &ln->mar[ln->ns]);
    ln->ns++;
    if (ln->state == LS_PEND && ln->ns == SDTMF_HDR_END) {
        uint8_t hb[6];
        for (int q = 0; q < 6; q++) hb[q] = (uint8_t)((ln->sym[SDTMF_PRE + 2 * q] << 4) | ln->sym[SDTMF_PRE + 2 * q + 1]);
        int t = hb[2] >> 4, comp = hb[2] & 15, n = hb[3], m = hb[4];
        if (sdtmf_crc8(hb, 5) != hb[5] || (hb[0] >> 4) != 1 || t > 2 || comp > 1 || m > n || n > SDTMF_MAX_CHARS) { ln->state = LS_SEARCH; return 0; }
        ln->need = SDTMF_HDR_END + 2 * (m + 2 + 2 * t);
        if (ln->need > SDTMF_MAX_SYMS) { ln->state = LS_SEARCH; return 0; }
        ln->state = LS_COMMIT;
    }
    if (ln->state == LS_COMMIT && ln->ns == ln->need) {
        ln->state = LS_SEARCH;
        return parse(ln->sym, ln->mar, ln->ns, res);
    }
    return 0;
}

static int stream_sample(sdtmf_stream_t *s, float v, sdtmf_rx_t *res)
{
    int j = s->j;
    for (int t = 0; t < 8; t++) { s->re[t] += v * T_CS[t][j]; s->im[t] -= v * T_SN[t][j]; }
    s->n++;
    if (++s->j < s->L) return 0;
    s->j = 0;
    int slot = s->nsub % 8;
    for (int t = 0; t < 8; t++) { s->B[slot][t][0] = s->re[t]; s->B[slot][t][1] = s->im[t]; s->re[t] = s->im[t] = 0.0f; }
    s->nsub++;
    if (s->nsub < 8 || s->nsub % (8 / SDTMF_LANES)) return 0;
    float e[8];
    for (int t = 0; t < 8; t++) {
        float ar = 0.0f, ai = 0.0f;
        for (int m = 0; m < 8; m++) {                         /* sub-block m of the window = ring slot (nsub - 8 + m) % 8 */
            const float *b = s->B[(s->nsub + m) % 8][t];
            ar += b[0] * T_RC[t][m] + b[1] * T_RS[t][m];       /* (b) * e^{-i w m L}, with e^{-i x} = cos x - i sin x */
            ai += b[1] * T_RC[t][m] - b[0] * T_RS[t][m];
        }
        e[t] = ar * ar + ai * ai;
    }
    int k = (s->nsub / (8 / SDTMF_LANES)) % SDTMF_LANES;
    if (lane_step(s, &s->lane[k], e, res)) {
        for (int i = 0; i < SDTMF_LANES; i++) if (i != k) s->lane[i].state = LS_SEARCH;
        res->offset = k; res->pos = s->n;
        return 1;
    }
    return 0;
}

int sdtmf_stream_push(sdtmf_stream_t *s, const float *x, int n, sdtmf_rx_t *res, int *used)
{
    for (int i = 0; i < n; i++) if (stream_sample(s, x[i], res)) { *used = i + 1; return 1; }
    *used = n; return 0;
}

int sdtmf_stream_push_s16(sdtmf_stream_t *s, const int16_t *x, int n, sdtmf_rx_t *res, int *used)
{
    for (int i = 0; i < n; i++) if (stream_sample(s, (float)x[i] * (1.0f / 32768.0f), res)) { *used = i + 1; return 1; }
    *used = n; return 0;
}
