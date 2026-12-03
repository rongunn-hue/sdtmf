#!/usr/bin/env python3
"""Two follow-up experiments on the Rev 0.5 reference modem (offline, AWGN only).
  python3 sim3.py orth <trials> out.csv   AFSK with orthogonal tones (1200/2400 Hz) vs Bell 202 (1200/2200), same method as sim2.py
  python3 sim3.py fec  <trials> out.csv   genie-aided bounded-distance RS estimate: for correction capability t bytes, the coded
        region is 114+2t bytes (payload+CRC16+2t parity, parity = random symbols); a frame succeeds if symbols 12..31 (last 4
        acquisition, sync, header) are all correct AND byte errors in the coded region <= t. True start offset assumed known.
        No RS decoder is implemented; erasures, interleaving and blind timing loss are not modelled."""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2

FS = S.FS


def make_afsk(f1, f0):
    def mod(bits, gain=0.4):
        sps = 40; ph = 0.0
        out = np.empty(len(bits) * sps); t = np.arange(sps) / FS
        for i, b in enumerate(bits):
            f = f1 if b else f0
            out[i * sps:(i + 1) * sps] = gain * 1.4142 * np.sin(ph + 2 * np.pi * f * t)
            ph = (ph + 2 * np.pi * f * sps / FS) % (2 * np.pi)
        return out
    def dem(x, start):
        sps = 40; k = (len(x) - start) // sps
        w = x[start:start + k * sps].reshape(k, sps); n = np.arange(sps)
        bank = np.array([np.exp(-2j * np.pi * f * n / FS) for f in (f1, f0)])
        e = np.abs(w @ bank.T) ** 2
        return (e[:, 0] > e[:, 1]).astype(np.int8)
    return mod, dem


def band_noise(rng, n, p, snr):
    F = np.fft.rfft(rng.normal(0, 1, n)); fr = np.fft.rfftfreq(n, 1 / FS)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, n)
    return nb * np.sqrt(p / 10 ** (snr / 10) / np.mean(nb ** 2))


def orth_point(a):
    snr, n = a
    sim2.afsk_mod, sim2.afsk_bits = make_afsk(1200, 2400)
    seed0 = zlib.crc32(('orth%.1f' % snr).encode())
    ok = sum(sim2.trial(('afsk', snr, seed0 + i))[0] == 'ok' for i in range(n))
    return snr, n, ok


def fec_point(a):
    mode, t, snr, n = a
    rng = np.random.default_rng(zlib.crc32(('fec%s%d%.1f' % (mode, t, snr)).encode()))
    base = S.frame_symbols(sim2.TXT)
    nsym = 32 + 2 * (114 + 2 * t)
    ok = 0; hist = np.zeros(12, int); headfail = 0
    for _ in range(n):
        tx = base[:32] + list(rng.integers(0, 16, nsym - 32))      # random coded region
        x0 = S.modulate(tx, mode)
        p = np.mean(x0 ** 2)
        off = int(rng.integers(0, 2000))
        x = np.concatenate([np.zeros(off), x0, np.zeros(300)])
        y = x + band_noise(rng, len(x), p, snr)
        rs, _ = S.demod_at(y, off, mode)
        rs = np.array(rs[:nsym]); ts = np.array(tx)
        e = rs != ts
        head_ok = not e[12:32].any()
        pr = e[32:].reshape(-1, 2).any(1)
        be = int(pr.sum())
        hist[min(be, 11)] += 1
        headfail += (not head_ok)
        ok += (head_ok and be <= t)
    return mode, t, snr, n, ok, headfail, ' '.join(map(str, hist))


if __name__ == '__main__':
    cmd, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    with Pool(7) as p, open(out, 'w') as f:
        if cmd == 'orth':
            f.write('snr_db,trials,ok\n')
            for r in p.imap_unordered(orth_point, [(float(s), n) for s in np.arange(4, 11.01, 0.5)]):
                f.write('%s,%s,%s\n' % r); f.flush()
        else:
            f.write('mode,t,snr_db,trials,ok,headfail,byte_err_hist_0_to_11plus\n')
            jobs = []
            for mode, rng_ in ((300, np.arange(3, 8.01, .5)), (75, np.arange(-2, 2.01, .5))):
                for t in (0, 1, 2, 4, 8):
                    jobs += [(mode, t, float(s), n) for s in rng_]
            for r in p.imap_unordered(fec_point, jobs):
                f.write(','.join(map(str, r)) + '\n'); f.flush()
