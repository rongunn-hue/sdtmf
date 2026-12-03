#!/usr/bin/env python3
"""FM-4..FM-7 impairments on the equivalent audio channel (offline). Baseline = FM2 discriminator-shaped noise with pre/de-emphasis, band 300-3000,
no limiter, fixed SNR per modem (1.5 dB above its 99% point in fm_200.csv). SNR is defined after any limiter, before tilt/dropout, as in fm.py.
  ppm   : receiver sample clock differs by +ppm (received signal resampled; the receiver has NO timing tracking: fixed symbol grid after start-offset search)
  tilt  : signal-only linear dB tilt across 450..2550 Hz (positive = high tones attenuated by tilt dB at 2550, low tones unchanged; negative = reverse)
  drop  : one dropout (signal zeroed, noise stays) of drop ms at a random position inside the frame
  burst : one burst of noise of burst ms at +burst_db relative to the signal power, random position inside the frame
Success is reported for 8-offset search with CRC accept ('multi') and for a single decode at the true start offset ('single').
usage: python3 fm2.py <trials> <out.csv> [quick]"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, sim3, fm

FS = S.FS
TXT = sim2.TXT
FIXED = {'sdtmf300': 7.0, 'bell202': 10.5, 'orthafsk': 12.2}
BASE = dict(pre=True, clip=None, noise='fm', band=(300, 3000), ppm=0, tilt=0.0, drop=0.0, burst=0.0, burst_db=0.0)


def chan(x, rng, snr, cfg, a, b):
    n = len(x)
    fr = np.fft.rfftfreq(n, 1 / FS)
    y = x
    if cfg['pre']:
        r0 = np.sqrt(np.mean(y ** 2))
        y = np.fft.irfft(np.fft.rfft(y) * (1j * fr / 1000.0), n)
        y *= r0 / np.sqrt(np.mean(y ** 2))
    if cfg['clip']:
        lim = cfg['clip'] * np.sqrt(np.mean(y ** 2)); y = np.clip(y, -lim, lim)
    ps = np.mean(y[a:b] ** 2)
    if cfg['tilt']:
        g = 10 ** (-cfg['tilt'] * np.clip((fr - 450.0) / 2100.0, 0, 1) / 20) if cfg['tilt'] > 0 else \
            10 ** (cfg['tilt'] * np.clip((2550.0 - fr) / 2100.0, 0, 1) / 20)
        y = np.fft.irfft(np.fft.rfft(y) * g, n)
    if cfg['drop']:
        L = int(cfg['drop'] * FS / 1000); s = int(rng.integers(a, b - L)); y = y.copy(); y[s:s + L] = 0
    F = np.fft.rfft(rng.normal(0, 1, n))
    if cfg['noise'] == 'fm': F = F * (fr / 1000.0)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, n)
    nb *= np.sqrt(ps / 10 ** (snr / 10) / np.mean(nb ** 2))
    if cfg['burst']:
        L = int(cfg['burst'] * FS / 1000); s = int(rng.integers(a, b - L)); nb = nb.copy()
        nb[s:s + L] *= 10 ** (cfg['burst_db'] / 20)
    y = y + nb
    if cfg['pre']:
        D = np.zeros_like(fr, dtype=complex); D[1:] = 1000.0 / (1j * fr[1:])
        y = np.fft.irfft(np.fft.rfft(y) * D, n)
    y = np.fft.irfft(np.fft.rfft(y) * fm.bpf(fr, *cfg['band']), n)
    if cfg['ppm']:
        t = np.arange(n) * (1 + cfg['ppm'] * 1e-6)
        y = np.interp(t, np.arange(n), y)
    return y


def decode(y, m, offs, dem=None):
    if isinstance(m, int):
        sps = S.BAUD[m]
        for o in offs:
            s, _ = S.demod_at(y, o, m)
            if any(isinstance(f, tuple) and f[2] == TXT for f in S.parse(s)): return True
    else:
        for o in offs:
            b = dem(y, o)
            for ph in range(4):
                if any(isinstance(f, tuple) and f[2] == TXT for f in S.parse(sim2.bits_to_syms(b, ph))): return True
    return False


def trial(args):
    mode, snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    m = fm.MODES[mode]; dem = None
    if isinstance(m, int): x0 = S.modulate(S.frame_symbols(TXT), m)
    else:
        mod, dem = sim3.make_afsk(m[1], m[2]); x0 = mod(sim2.TXBITS)
    off = int(rng.integers(0, 2000)); a = off + 400
    x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
    y = chan(x, rng, snr, cfg, a, a + len(x0))
    sps = S.BAUD[m] if isinstance(m, int) else 40
    multi = decode(y, m, range(0, sps, sps // 8), dem)
    single = decode(y, m, [a], dem)
    return multi, single


def point(args):
    cname, cfg, mode, n = args
    seed0 = zlib.crc32((cname + mode).encode())
    r = [trial((mode, FIXED[mode], seed0 + i, cfg)) for i in range(n)]
    return cname, mode, FIXED[mode], n, sum(x[0] for x in r), sum(x[1] for x in r)


def configs():
    c = {'baseline': {}}
    for p in (50, 100, 200, 500, 1000, 2000, -200, -1000): c['FM4_ppm%+d' % p] = dict(ppm=p)
    for t in (3, 6, 9, 12): c['FM5_tilt_high_atten_%ddB' % t] = dict(tilt=t); c['FM5_tilt_low_atten_%ddB' % t] = dict(tilt=-t)
    for d in (1, 2, 5, 10, 20): c['FM6_dropout_%dms' % d] = dict(drop=d)
    for d in (2, 5, 10): c['FM6_burst_%dms_+10dB' % d] = dict(burst=d, burst_db=10.0)
    c['FM7_combined_A'] = dict(ppm=100, tilt=3, band=(400, 2700), drop=2)
    c['FM7_combined_B'] = dict(ppm=100, tilt=6, band=(500, 2500), drop=5, burst=5, burst_db=10.0)
    c['FM7_combined_C'] = dict(ppm=100, tilt=3, clip=2.0, drop=2)
    return {k: dict(BASE, **v) for k, v in c.items()}


if __name__ == '__main__':
    n = int(sys.argv[1]); out = sys.argv[2]; quick = len(sys.argv) > 3
    cf = configs()
    if quick: cf = {k: cf[k] for k in ('baseline', 'FM4_ppm+500', 'FM6_dropout_5ms')}
    jobs = [(k, v, m, n) for k, v in cf.items() for m in FIXED]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('config,mode,snr_db,trials,ok_multi,ok_single\n')
        for r in p.imap_unordered(point, jobs):
            f.write(','.join(map(str, r)) + '\n'); f.flush()
