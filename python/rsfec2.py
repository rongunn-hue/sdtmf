#!/usr/bin/env python3
"""Follow-up diagnostics for rsfec.py (offline). Receiver A only (Bq identical in the tested channels), SDTMF-300.
Policies: 'err' = errors-only RS; '2stage' = errors-only first, then erasures (lowest-margin bytes below 2.0, at most 2t) if that fails.
Per frame, over all 8 start offsets: success; hdr_seen = some offset gave a header whose CRC-8 passed and fields were valid (so acquisition+header region survived);
rs_miscorrect = number of (offset) decodes where RS returned a word but the CRC-16 then rejected it (decoder 'corrected' to a wrong word);
wrong_accept = CRC passed but text differs from transmitted (should be 0).
Failures are classified: 'no header' (preamble/header region lost) vs 'header ok, payload lost'.
usage: python3 rsfec2.py <trials> <out.csv>"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, fm2, comp, rs256, rsfec

TXT = sim2.TXT; SPS = rsfec.SPS


def try_frame(syms, mar, policy):
    pat = S.ACQ[-4:] + S.SYNC
    st = dict(hdr=False, mis=0, wrong=0, txt=None)
    for i in range(len(syms) - len(pat) - 11):
        if syms[i:i + len(pat)] != pat: continue
        j = i + len(pat)
        hb = bytes((syms[j + 2 * k] << 4) | syms[j + 2 * k + 1] for k in range(6)); hdr = hb[:5]
        if S.crc8(hdr) != hb[5]: continue
        ver, enc, n, m = hdr[0] >> 4, hdr[2], hdr[3], hdr[4]; t, cp = enc >> 4, enc & 15
        if ver != 1 or t > 2 or cp > 1 or not (0 <= m <= n <= 128): continue
        st['hdr'] = True
        c0 = j + 12; nb = m + 2 + 2 * t
        if c0 + 2 * nb > len(syms): continue
        cw = bytes((syms[c0 + 2 * k] << 4) | syms[c0 + 2 * k + 1] for k in range(nb))
        attempts = [[]]
        if policy == '2stage':
            cand = sorted((min(mar[c0 + 2 * k], mar[c0 + 2 * k + 1]), k) for k in range(nb))
            attempts.append([k for v, k in cand if v < 2.0][:2 * t])
        for er in attempts:
            out = rs256.decode(cw, 2 * t, er)
            if out is None: continue
            pay, c = out[0][:m], int.from_bytes(out[0][m:m + 2], 'big')
            if S.crc16(hdr + pay) != c: st['mis'] += 1; continue
            try: txt = pay.decode('ascii') if cp == 0 else S.unpack7(pay, n)
            except ValueError: continue
            if txt == TXT: st['txt'] = txt; return st
            st['wrong'] += 1
    return st


def decode_variant(y, t, policy):
    hdr = False; mis = wrong = 0
    for o in range(0, SPS, SPS // 8):
        E = comp.energies(y, o)
        syms, mar = rsfec.stream(E, 'A', 0)
        s = try_frame(syms, mar, policy)
        hdr |= s['hdr']; mis += s['mis']; wrong += s['wrong']
        if s['txt'] is not None: return 1, 1, mis, wrong
    return 0, int(hdr), mis, wrong


def trial(args):
    snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    off = int(rng.integers(0, 2000)); a = off + 400
    res = {}
    for t in (1, 2):
        x0 = S.modulate(rsfec.frame_fec(TXT, t), 300)
        x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
        y = fm2.chan(x, np.random.default_rng(seed * 7 + 1), snr, cfg, a, a + len(x0))
        for pol in ('err', '2stage'):
            res[(t, pol)] = decode_variant(y, t, pol)
    return res


def point(args):
    name, cfg, snr, n = args
    seed0 = zlib.crc32(('rs2%s%.1f' % (name, snr)).encode())
    tot = {}
    for i in range(n):
        for k, v in trial((snr, seed0 + i, cfg)).items():
            a = tot.setdefault(k, [0, 0, 0, 0, 0])      # ok, fail_nohdr, fail_hdrok, mis, wrong
            a[0] += v[0]; a[1] += (v[0] == 0 and v[1] == 0); a[2] += (v[0] == 0 and v[1] == 1); a[3] += v[2]; a[4] += v[3]
    return name, snr, n, tot


if __name__ == '__main__':
    n, out = int(sys.argv[1]), sys.argv[2]
    awgn = dict(fm2.BASE, pre=False, noise='white'); base = dict(fm2.BASE)
    jobs = [('awgn', awgn, s, n) for s in (4.0, 5.0)] + \
           [('drop%dms' % d, dict(base, drop=d), 8.5, n) for d in (3, 5, 10)] + \
           [('burst5ms', dict(base, burst=5, burst_db=10.0), 8.5, n)]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('config,snr_db,trials,t,policy,ok,fail_no_header,fail_header_ok,rs_miscorrect,wrong_accept\n')
        for name, snr, nn, tot in p.imap_unordered(point, jobs):
            for (t, pol), v in sorted(tot.items()):
                f.write('%s,%.1f,%d,%d,%s,%d,%d,%d,%d,%d\n' % (name, snr, nn, t, pol, *v))
            f.flush()
