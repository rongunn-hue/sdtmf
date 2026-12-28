/* Host test of src/sdtmf/sdtmf.c against Python reference data (tests/sdtmf/gen_ref.py). usage: sdtmf_host_test <refdir> */
#include "../../src/sdtmf/sdtmf.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

static int fails;
static sdtmf_stream_t ST;
/* run a stream over x in odd-sized chunks; returns frames decoded, and the matching-text count */
static int stream_run(const float *x, int n, int baud, int comp, int chunk, const char **want, int nwant, int *good)
{
    sdtmf_stream_init(&ST, baud, comp); int fr = 0; *good = 0; int at = 0;
    while (at < n) { int m = n - at < chunk ? n - at : chunk, used; sdtmf_rx_t rx; memset(&rx, 0, sizeof rx);
        int r = sdtmf_stream_push(&ST, x + at, m, &rx, &used); at += used;
        if (r) { if (fr < nwant && !strcmp(rx.text, want[fr])) (*good)++; fr++; } }
    return fr;
}
#define CHECK(name, cond) do { int _c = (cond); if (!_c) fails++; printf("%-46s %s\n", name, _c ? "ok" : "FAIL"); } while (0)

static float *loadf(const char *path, int *n)
{
    FILE *f = fopen(path, "rb"); if (!f) { perror(path); exit(2); }
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    float *p = malloc((size_t)sz); if (fread(p, 1, (size_t)sz, f) != (size_t)sz) exit(2); fclose(f); *n = (int)(sz / 4); return p;
}

int main(int argc, char **argv)
{
    char path[512]; const char *dir = argc > 1 ? argv[1] : ".";
    sdtmf_rs_init();
    CHECK("crc8 check 0xF4", sdtmf_crc8((const uint8_t *)"123456789", 9) == 0xF4);
    CHECK("crc16 check 0x29B1", sdtmf_crc16((const uint8_t *)"123456789", 9) == 0x29B1);
    { uint8_t p[16]; int m = sdtmf_pack7("AB", 2, p); CHECK("pack7 AB = 83 08", m == 2 && p[0] == 0x83 && p[1] == 0x08);
      char o[8]; CHECK("unpack7 AB", sdtmf_unpack7(p, 2, 2, o) == 0 && !memcmp(o, "AB", 2));
      p[1] |= 1; CHECK("unpack7 rejects nonzero padding", sdtmf_unpack7(p, 2, 2, o) < 0); }
    { uint8_t d[16] = {32,91,11,120,209,114,220,77,67,64,236,17,236,17,236,17}, par[10], want[10] = {196,35,39,119,235,215,231,226,93,23};
      sdtmf_rs_encode(d, 16, 10, par); CHECK("RS parity = QR 1-M HELLO WORLD (external)", !memcmp(par, want, 10)); }
    /* RS random: errors and erasures within 2e+s <= nsym */
    { srand(5); int bad = 0, tot = 0;
      for (int nsym = 2; nsym <= 8; nsym += 2) for (int it = 0; it < 400; it++) {
          uint8_t m[120], cw[130], r[130], era[8]; int k = 1 + rand() % 114;
          for (int i = 0; i < k; i++) m[i] = (uint8_t)rand();
          memcpy(cw, m, (size_t)k); sdtmf_rs_encode(m, k, nsym, cw + k); int n = k + nsym; memcpy(r, cw, (size_t)n);
          int e = rand() % (nsym / 2 + 1), s = rand() % (nsym - 2 * e + 1), ne = 0; uint8_t used[130] = {0};
          for (int q = 0; q < e + s; q++) { int p; do p = rand() % n; while (used[p]); used[p] = 1; if (q < s) { era[ne++] = (uint8_t)p; r[p] = (uint8_t)rand(); } else r[p] ^= (uint8_t)(1 + rand() % 255); }
          int rc = sdtmf_rs_decode(r, n, nsym, era, ne); tot++;
          if (rc < 0 || memcmp(r, cw, (size_t)n)) bad++; }
      char nm[64]; snprintf(nm, sizeof nm, "RS random errors+erasures (%d)", tot); CHECK(nm, bad == 0); }
    /* frames vs Python */
    { snprintf(path, sizeof path, "%s/frames.txt", dir); FILE *f = fopen(path, "r"); if (!f) { perror(path); return 2; }
      char name[32], hex[2048], sh[1024]; int t, bad = 0, nf = 0;
      while (fscanf(f, "%31s %d %2047s %1023s", name, &t, hex, sh) == 4) {
          char text[130]; int n = 0; if (strcmp(hex, "-")) for (; hex[2 * n]; n++) { unsigned v; sscanf(hex + 2 * n, "%2x", &v); text[n] = (char)v; }
          uint8_t sym[SDTMF_MAX_SYMS]; int ns = sdtmf_frame(text, n, 0, 0, t, sym); char got[1024];
          for (int i = 0; i < ns; i++) got[i] = "0123456789ABCDEF"[sym[i]];
          got[ns > 0 ? ns : 0] = 0; nf++;
          if (ns < 0 || strcmp(got, sh)) { bad++; printf("  frame mismatch %s t=%d\n", name, t); } }
      fclose(f); char nm[64]; snprintf(nm, sizeof nm, "frames identical to Python (%d)", nf); CHECK(nm, bad == 0 && nf > 0); }
    /* modulator vs Python */
    { char text[130]; memset(text, 0, sizeof text);
      for (int i = 0; i < 128; i++) text[i] = "CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST "[i % 17];
      uint8_t sym[SDTMF_MAX_SYMS]; int ns = sdtmf_frame(text, 128, 0, 0, 1, sym);
      int bauds[3] = {300, 150, 75};
      for (int bi = 0; bi < 3; bi++) {
          snprintf(path, sizeof path, "%s/mod%d.f32", dir, bauds[bi]); int n; float *ref = loadf(path, &n);
          float *y = malloc(sizeof(float) * (size_t)n); sdtmf_tx_t tx; sdtmf_tx_start(&tx, sym, ns, bauds[bi]);
          int w = sdtmf_tx_samples(&tx, y, n); double mx = 0; for (int i = 0; i < n; i++) { double d = fabs(y[i] - ref[i]); if (d > mx) mx = d; }
          char nm[64]; snprintf(nm, sizeof nm, "modulator %d baud = Python (max err %.1e)", bauds[bi], mx); CHECK(nm, w == n && mx < 2e-3);
          if (bauds[bi] == 150 || bauds[bi] == 75) { sdtmf_rx_t rx; memset(&rx, 0, sizeof rx); float *pad = calloc((size_t)n + 4000, sizeof(float)); memcpy(pad + 777, y, sizeof(float) * (size_t)n);
              int ok = sdtmf_rx_buffer(pad, n + 4000, bauds[bi], 1, &rx); snprintf(nm, sizeof nm, "loopback %d baud (C tx -> C rx)", bauds[bi]); CHECK(nm, ok && !strcmp(rx.text, text)); free(pad); }
          free(y); free(ref); } }
    /* noisy channel files */
    { snprintf(path, sizeof path, "%s/noisy.txt", dir); FILE *f = fopen(path, "r"); char fn[64], name[64]; int baud, t, len, pa, pb;
      int sA = 0, sB = 0; int tot = 0, cA = 0, cB = 0, pA = 0, pB = 0, agreeA = 0, agreeB = 0; char last[64] = ""; int gA = 0, gB = 0, gp = 0, gpb = 0;
      char want[130]; for (int i = 0; i < 128; i++) want[i] = "CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST CQ CQ CQ DE TEST "[i % 17]; want[128] = 0;
      printf("%-14s %2s %6s %6s %6s %6s   (8 files each; ok counts)\n", "condition", "t", "pyA", "cA", "pyBq", "cBq");
      while (f && fscanf(f, "%63s %63s %d %d %d %d %d", fn, name, &baud, &t, &len, &pa, &pb) == 7) {
          snprintf(path, sizeof path, "%s/%s", dir, fn); int n; float *x = loadf(path, &n); sdtmf_rx_t rx;
          memset(&rx, 0, sizeof rx); int a = sdtmf_rx_buffer(x, n, baud, 0, &rx) && !strcmp(rx.text, want);
          memset(&rx, 0, sizeof rx); int b = sdtmf_rx_buffer(x, n, baud, 1, &rx) && !strcmp(rx.text, want);
          { const char *w1[1] = {want}; int g; stream_run(x, n, baud, 0, 997, w1, 1, &g); sA += g; stream_run(x, n, baud, 1, 997, w1, 1, &g); sB += g; }
          free(x);
          char key[80]; snprintf(key, sizeof key, "%s t=%d", name, t);
          if (strcmp(key, last)) { if (last[0]) printf("%-14s    %6d %6d %6d %6d\n", last, gp, gA, gpb, gB); strcpy(last, key); gA = gB = gp = gpb = 0; }
          gA += a; gB += b; gp += pa; gpb += pb; cA += a; cB += b; pA += pa; pB += pb; agreeA += (a == pa); agreeB += (b == pb); tot++; }
      printf("%-14s    %6d %6d %6d %6d\n", last, gp, gA, gpb, gB); if (f) fclose(f);
      printf("totals over %d files: Python A %d, C A %d; Python Bq %d, C Bq %d; per-file agreement A %d/%d, Bq %d/%d\n", tot, pA, cA, pB, cB, agreeA, tot, agreeB, tot);
      printf("streaming receiver over the same files: A %d, Bq %d  (buffered: A %d, Bq %d)\n", sA, sB, cA, cB);
      CHECK("stream A within 3 files of buffered", abs(sA - cA) <= 3);
      CHECK("stream Bq within 3 files of buffered", abs(sB - cB) <= 3);
      CHECK("C receive A within 3 files of Python", abs(cA - pA) <= 3);
      CHECK("C receive Bq within 3 files of Python", abs(cB - pB) <= 3); }
    /* back-to-back frames, odd gaps (not symbol aligned), re-acquisition per frame, all three rates */
    { static const char *tx_[6] = {"FIRST FRAME 0", "second frame, with different length text.", "THIRD", "Fourth back to back with zero gap AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "5th after a tiny gap", "LAST ONE"};
      static const int gap[6] = {3111, 0, 4877, 0, 77, 9001};
      static const int tt[6] = {0, 1, 0, 2, 0, 1};
      int bauds2[3] = {300, 150, 75};
      for (int bi = 0; bi < 3; bi++) {
          int sps = 48000 / bauds2[bi]; int cap = 6 * (300 * sps + 10000) + 20000; float *x = calloc((size_t)cap, sizeof(float)); int at = 0;
          for (int f = 0; f < 6; f++) { uint8_t sy[SDTMF_MAX_SYMS]; int ns2 = sdtmf_frame(tx_[f], (int)strlen(tx_[f]), (uint8_t)f, 0, tt[f], sy); sdtmf_tx_t t2; sdtmf_tx_start(&t2, sy, ns2, bauds2[bi]);
              at += gap[f]; at += sdtmf_tx_samples(&t2, x + at, cap - at); }
          at += 5000; int g; int fr = stream_run(x, at, bauds2[bi], 1, 1024, tx_, 6, &g);
          char nm[80]; snprintf(nm, sizeof nm, "stream 6 odd-gap frames @%d baud (%d decoded, %d exact)", bauds2[bi], fr, g); CHECK(nm, fr == 6 && g == 6);
          fr = stream_run(x, at, bauds2[bi], 0, 333, tx_, 6, &g);
          snprintf(nm, sizeof nm, "stream 6 odd-gap frames @%d baud, plain A", bauds2[bi]); CHECK(nm, fr == 6 && g == 6);
          free(x); } }
    /* silence / noise only: no frames */
    { float *x = malloc(sizeof(float) * 200000); unsigned r = 12345; for (int i = 0; i < 200000; i++) { r = r * 1664525u + 1013904223u; x[i] = ((float)(r >> 8) / 16777216.0f - 0.5f) * 0.5f; }
      int g; int fr = stream_run(x, 200000, 300, 1, 777, NULL, 0, &g); CHECK("stream: noise only gives no false frames", fr == 0); free(x); }
    printf("%s\n", fails ? "FAILURES" : "ALL PASS");
    return fails != 0;
}
