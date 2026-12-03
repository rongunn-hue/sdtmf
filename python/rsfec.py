#!/usr/bin/env python3
"""Real Reed-Solomon (rs256.py) in the SDTMF-300 frame, decoded through the modem, with and without erasure marking. Offline simulation.
Frame: ACQ+SYNC | header(5 bytes: 0x10, seq 0, (t<<4)|comp, N, M) | CRC-8 | codeword = (payload || CRC-16) + 2t RS parity bytes. t=0: no parity (= Rev 0.5).
CRC-16 is over header||payload (as Rev 0.5). FEC nibble t (1 -> 2 parity bytes, 2 -> 4 parity bytes) is an EXPERIMENTAL assignment only.
Receivers: A (existing energy argmax) and Bq (preamble quadratic compensation, comp.py), each with the 8-offset search, CRC accept.
Erasures: per symbol margin = ratio of best to second-best (gain-normalised) tone energy within a group, minimum over the two groups; a byte is a candidate erasure
if min margin of its two symbols < thr; the lowest-margin candidates are erased, at most 2t. thr=None: errors only.
Channels: 'awgn' (white noise in 300-3000, no emphasis; SNR as sim2/fm2) and FM-2 baseline with a dropout of D ms or a +10 dB noise burst.
usage: python3 rsfec.py awgn <trials> <out.csv> | burst <trials> <out.csv>"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, fm2, comp, rs256

TXT = sim2.TXT
SPS = S.BAUD[300]
THRS = (None, 2.0, 4.0)


def frame_fec(text, t):
    raw = text.encode('ascii'); pk = S.pack7(text)
    comp_, pay = (1, pk) if len(pk) < len(raw) else (0, raw)
    hdr = bytes([0x10, 0, (t << 4) | comp_, len(text), len(pay)])
    body = pay + S.crc16(hdr + pay).to_bytes(2, 'big')
    cw = rs256.encode(body, 2 * t) if t else body
    return S.ACQ + S.SYNC + S.nibbles(hdr) + S.nibbles([S.crc8(hdr)]) + S.nibbles(cw)


def parse_fec(syms, mar, thr):
    pat = S.ACQ[-4:] + S.SYNC
    for i in range(len(syms) - len(pat) - 11):
        if syms[i:i + len(pat)] != pat: continue
        j = i + len(pat)
        hb = bytes((syms[j + 2 * k] << 4) | syms[j + 2 * k + 1] for k in range(6))
        hdr = hb[:5]
        if S.crc8(hdr) != hb[5]: continue
        ver, enc, n, m = hdr[0] >> 4, hdr[2], hdr[3], hdr[4]
        t, comp_ = enc >> 4, enc & 15
        if ver != 1 or t > 2 or comp_ > 1 or not (0 <= m <= n <= 128): continue
        c0 = j + 12; nb = m + 2 + 2 * t
        if c0 + 2 * nb > len(syms): continue
        cw = bytes((syms[c0 + 2 * k] << 4) | syms[c0 + 2 * k + 1] for k in range(nb))
        if t == 0:
            msg = cw
        else:
            er = []
            if thr is not None:
                cand = sorted((min(mar[c0 + 2 * k], mar[c0 + 2 * k + 1]), k) for k in range(nb))
                er = [k for v, k in cand if v < thr][:2 * t]
            out = rs256.decode(cw, 2 * t, er)
            if out is None: continue
            msg = out[0]
        pay, c = msg[:m], int.from_bytes(msg[m:m + 2], 'big')
        if S.crc16(hdr + pay) != c: continue
        try: txt = pay.decode('ascii') if comp_ == 0 else S.unpack7(pay, n)
        except ValueError: continue
        return txt
    return None


def stream(E, rx, a_true):
    """returns (symbols, margins) from tone energies for receiver rx"""
    if rx == 'A':
        i = 0; amp = np.ones(8); s2 = 1.0
        syms = list(4 * E[:, :4].argmax(1) + E[:, 4:].argmax(1))
        En = E
    else:
        i, _ = comp.locate(E)
        amp, s2 = comp.estimate(E, i, 'Bq')
        syms = comp.decide(E[i:], amp, s2)
        En = E[i:] / amp ** 2
    lo = np.sort(En[:, :4], 1); hi = np.sort(En[:, 4:], 1) if rx == 'A' else np.sort(En[:, 4:], 1)
    if rx == 'A': lo = np.sort(En[:, :4], 1); hi = np.sort(En[:, 4:], 1)
    mar = np.minimum(lo[:, -1] / np.maximum(lo[:, -2], 1e-30), hi[:, -1] / np.maximum(hi[:, -2], 1e-30))
    return syms, list(mar)


def decode_all(y, rx, a_true):
    ok = {t: False for t in THRS}
    for o in range(0, SPS, SPS // 8):
        E = comp.energies(y, o)
        syms, mar = stream(E, rx, a_true)
        for thr in THRS:
            if not ok[thr] and parse_fec(syms, mar, thr) == TXT: ok[thr] = True
        if all(ok.values()): break
    return ok


def trial(args):
    snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    off = int(rng.integers(0, 2000)); a = off + 400
    res = {}
    # same noise realisation for all variants: channel applied to each frame (lengths differ), so re-seed per frame length via same rng state copy
    for t in (0, 1, 2):
        x0 = S.modulate(frame_fec(TXT, t), 300)
        x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
        r2 = np.random.default_rng(seed * 7 + 1)
        y = fm2.chan(x, r2, snr, cfg, a, a + len(x0))
        for rx in ('A', 'Bq'):
            ok = decode_all(y, rx, a)
            for thr in THRS:
                if t == 0 and thr is not None: continue
                res[(t, rx, thr)] = ok[thr]
    return res


def point(args):
    name, cfg, snr, n = args
    seed0 = zlib.crc32(('rs%s%.1f' % (name, snr)).encode())
    tot = {}
    for i in range(n):
        for k, v in trial((snr, seed0 + i, cfg)).items(): tot[k] = tot.get(k, 0) + v
    return name, snr, n, tot


if __name__ == '__main__':
    kind, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    if kind == 'awgn':
        cfg = dict(fm2.BASE, pre=False, noise='white')
        jobs = [('awgn', cfg, float(s), n) for s in (3, 4, 5, 6, 7, 8, 9, 10)]
    else:
        base = dict(fm2.BASE)
        jobs = [('drop%dms' % d, dict(base, drop=d), 8.5, n) for d in (1, 2, 3, 5)] + \
               [('burst%dms' % d, dict(base, burst=d, burst_db=10.0), 8.5, n) for d in (2, 5)]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('config,snr_db,trials,t,rx,thr,ok\n')
        for name, snr, nn, tot in p.imap_unordered(point, jobs):
            for (t, rx, thr), v in sorted(tot.items(), key=lambda kv: str(kv[0])):
                f.write('%s,%.1f,%d,%d,%s,%s,%d\n' % (name, snr, nn, t, rx, thr, v))
            f.flush()
