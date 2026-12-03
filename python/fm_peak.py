#!/usr/bin/env python3
"""Equal-peak-deviation comparison and transmitter drive sweep (equivalent audio channel, offline).
Chain: modem audio -> pre-emphasis (6 dB/oct, 1 kHz ref) -> drive scaling so the peak equals d x L -> hard limiter at +/-L (L=1)
       -> + discriminator-shaped noise (power ~ f^2) -> de-emphasis -> 300-3000 Hz receive band -> modem.
d <= 1 is linear (no clipping); d > 1 clips. SNR_ref = (L^2/2) / noise_ms in 300-3000 Hz, i.e. relative to a full-scale sinusoid at
the limiter level, so a modem that uses its peak range fully but has a higher crest factor shows a lower signal power at equal SNR_ref.
Records: clipped-sample fraction, post-limiter signal power relative to L^2/2, frame success.
usage: python3 fm_peak.py <trials> <out.csv> [quick]"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, fm

FS = S.FS
TXT = sim2.TXT


def chan(x, rng, snr_ref, d, a, b):
    n = len(x)
    fr = np.fft.rfftfreq(n, 1 / FS)
    y = np.fft.irfft(np.fft.rfft(x) * (1j * fr / 1000.0), n)
    y *= d / np.max(np.abs(y[a + 1500:b - 1500]))     # peak measured in the frame interior; the buffer-edge steps are artefacts
    clipfrac = float(np.mean(np.abs(y[a:b]) >= 1.0))
    y = np.clip(y, -1.0, 1.0)
    pw = float(np.mean(y[a:b] ** 2))
    F = np.fft.rfft(rng.normal(0, 1, n)) * (fr / 1000.0)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, n)
    nb *= np.sqrt(0.5 / 10 ** (snr_ref / 10) / np.mean(nb ** 2))
    y = y + nb
    D = np.zeros_like(fr, dtype=complex); D[1:] = 1000.0 / (1j * fr[1:])
    y = np.fft.irfft(np.fft.rfft(y) * D, n)
    y = np.fft.irfft(np.fft.rfft(y) * fm.bpf(fr, 300, 3000), n)
    return y, clipfrac, pw


def trial(args):
    mode, snr, d, seed = args
    rng = np.random.default_rng(seed)
    m = fm.MODES[mode]
    if isinstance(m, int):
        x0 = S.modulate(S.frame_symbols(TXT), m)
    else:
        mod, dem = __import__('sim3').make_afsk(m[1], m[2])
        x0 = mod(sim2.TXBITS)
    off = int(rng.integers(0, 2000))
    x = np.concatenate([np.zeros(off + 400), x0, np.zeros(700)])
    y, cf, pw = chan(x, rng, snr, d, off + 400, off + 400 + len(x0))
    ok = False
    if isinstance(m, int):
        sps = S.BAUD[m]
        for o in range(0, sps, sps // 8):
            s, _ = S.demod_at(y, o, m)
            if any(isinstance(f, tuple) and f[2] == TXT for f in S.parse(s)):
                ok = True; break
    else:
        for o in range(0, 40, 5):
            b = dem(y, o)
            for ph in range(4):
                if any(isinstance(f, tuple) and f[2] == TXT for f in S.parse(sim2.bits_to_syms(b, ph))):
                    ok = True; break
            if ok: break
    return ok, cf, pw


def point(a):
    mode, snr, d, n = a
    seed0 = zlib.crc32(('pk%s%.1f%.2f' % (mode, snr, d)).encode())
    r = [trial((mode, snr, d, seed0 + i)) for i in range(n)]
    return mode, snr, d, n, sum(x[0] for x in r), float(np.mean([x[1] for x in r])), float(np.mean([x[2] for x in r])) / 0.5


if __name__ == '__main__':
    n = int(sys.argv[1]); out = sys.argv[2]; quick = len(sys.argv) > 3
    drives = [1.0, 1.5] if quick else [0.7, 1.0, 1.25, 1.5, 2.0, 2.5]
    snrs = [8.0, 12.0] if quick else list(np.arange(2, 22.01, 1.0))
    jobs = [(m, float(s), d, n) for m in fm.MODES for d in drives for s in snrs]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('mode,snr_ref_db,drive,trials,ok,clip_fraction,signal_power_rel_halfL2\n')
        for r in p.imap_unordered(point, jobs):
            f.write(','.join(map(str, r)) + '\n'); f.flush()
