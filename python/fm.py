#!/usr/bin/env python3
"""Equivalent audio-channel model for an FM voice link (NOT an RF FM simulation, NOT a measured radio). Offline.
Chain: tx audio -> [pre-emphasis] -> [limiter] -> + noise (at the discriminator) -> [de-emphasis] -> receive band-pass -> modem.
  pre-emphasis : ideal 6 dB/octave, H = j f/1000 (gain 1 at 1 kHz, 0.45 at 450 Hz, 2.55 at 2550 Hz), applied in FFT domain, rms restored
  limiter      : hard clip at +/- c x rms of the (pre-emphasised) signal; c=None means no limiter
  noise        : Gaussian, 'white' or 'fm' (power spectrum proportional to f^2, the discriminator-noise shape), measured in 300-3000 Hz;
                 SNR = signal mean-square (after limiter) / noise mean-square in 300-3000 Hz, same definition for every modem
  de-emphasis  : 1/(j f/1000)
  receive BPF  : 4th-order Butterworth magnitude high-pass at lo and low-pass at hi, zero phase (FFT domain; no group-delay distortion yet)
usage: python3 fm.py <trials> <out.csv> [quick]"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, sim3

FS = S.FS
TXT = sim2.TXT


def apply(x, H, fr):
    return np.fft.irfft(np.fft.rfft(x) * H(fr), len(x))


def bpf(fr, lo, hi):
    f = np.maximum(fr, 1e-9)
    return 1 / np.sqrt(1 + (lo / f) ** 8) / np.sqrt(1 + (f / hi) ** 8)


def channel(x, rng, snr, cfg):
    n = len(x)
    fr = np.fft.rfftfreq(n, 1 / FS)
    y = x
    if cfg['pre']:
        r0 = np.sqrt(np.mean(y ** 2))
        y = np.fft.irfft(np.fft.rfft(y) * (1j * fr / 1000.0), n)
        y *= r0 / np.sqrt(np.mean(y ** 2))
    if cfg['clip']:
        lim = cfg['clip'] * np.sqrt(np.mean(y ** 2))
        y = np.clip(y, -lim, lim)
    ps = np.mean(y ** 2)
    F = np.fft.rfft(rng.normal(0, 1, n))
    if cfg['noise'] == 'fm':
        F = F * (fr / 1000.0)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, n)
    nb *= np.sqrt(ps / 10 ** (snr / 10) / np.mean(nb ** 2))
    y = y + nb
    if cfg['pre']:
        Y = np.fft.rfft(y)
        D = np.zeros_like(fr, dtype=complex)
        D[1:] = 1000.0 / (1j * fr[1:])
        y = np.fft.irfft(Y * D, n)
    lo, hi = cfg['band']
    return apply(y, lambda f: bpf(f, lo, hi), fr)


MODES = {'sdtmf300': 300, 'bell202': ('afsk', 1200, 2200), 'orthafsk': ('afsk', 1200, 2400)}


def trial(args):
    mode, snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    m = MODES[mode]
    syms = S.frame_symbols(TXT)
    if m == 300 or isinstance(m, int):
        x0 = S.modulate(syms, m)
    else:
        mod, dem = sim3.make_afsk(m[1], m[2])
        x0 = mod(sim2.TXBITS)
    off = int(rng.integers(0, 2000))
    x = np.concatenate([np.zeros(off + 400), x0, np.zeros(700)])     # padding so filter tails stay in the buffer
    y = channel(x, rng, snr, cfg)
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
    return ok


def point(a):
    cname, cfg, mode, snr, n = a
    seed0 = zlib.crc32(('%s%s%.1f' % (cname, mode, snr)).encode())
    ok = sum(trial((mode, snr, seed0 + i, cfg)) for i in range(n))
    return cname, mode, snr, n, ok


CONFIGS = {
    'awgn_control': dict(pre=False, clip=None, noise='white', band=(300, 3000)),
    'FM1_400-2700': dict(pre=False, clip=None, noise='white', band=(400, 2700)),
    'FM1_500-2500': dict(pre=False, clip=None, noise='white', band=(500, 2500)),
    'FM2_pre_whitenoise': dict(pre=True, clip=None, noise='white', band=(300, 3000)),
    'FM2_pre_fmnoise': dict(pre=True, clip=None, noise='fm', band=(300, 3000)),
    'FM3_clip2.0_fmnoise': dict(pre=True, clip=2.0, noise='fm', band=(300, 3000)),
    'FM3_clip1.5_fmnoise': dict(pre=True, clip=1.5, noise='fm', band=(300, 3000)),
    'FM3_clip1.0_fmnoise': dict(pre=True, clip=1.0, noise='fm', band=(300, 3000)),
}
GRID = {'sdtmf300': np.arange(2, 15.01, 1.0), 'bell202': np.arange(4, 20.01, 1.0), 'orthafsk': np.arange(4, 20.01, 1.0)}

if __name__ == '__main__':
    n = int(sys.argv[1]); out = sys.argv[2]
    quick = len(sys.argv) > 3
    jobs = []
    for cn, cfg in CONFIGS.items():
        for m, g in GRID.items():
            for s in (g[[4, 8]] if quick else g):
                jobs.append((cn, cfg, m, float(s), n))
    with Pool(7) as p, open(out, 'w') as f:
        f.write('config,mode,snr_db,trials,ok\n')
        for r in p.imap_unordered(point, jobs):
            f.write(','.join(map(str, r)) + '\n'); f.flush()
