#!/usr/bin/env python3
"""WP1: equal DIFFERENTIAL tone attenuation comparison, and WP2: B vs Bq with more trials. Offline.
Tilt definition here: gain falls linearly in dB with frequency across the modem's OWN tone span, D dB between its lowest and highest tone,
and the LEAST attenuated tone is at 0 dB (so absolute attenuation of the best tone = 0 for every modem; mean attenuation is D/2 for the
2-tone modems and D/2 for SDTMF's span-average too, but it differs for individual tones). Direction 'low': low tones attenuated; 'high': high tones.
Outside the span the gain is clamped. SNR is defined BEFORE the tilt (as in fm2): signal power before tilt over noise power. Fixed SNR per modem as in fm2
(1.5 dB over its own 99% point: SDTMF 7.0, Bell202 10.5, orth AFSK 12.2). SDTMF receivers: A (existing) and Bq (quadratic compensation); AFSK: existing receivers.
usage: python3 tilt_match.py match <trials> <out.csv> | bq <trials> <out.csv>"""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S
import sim2, sim3, fm, fm2, comp

FS = S.FS
SPAN = {'sdtmf300': (450.0, 2550.0), 'bell202': (1200.0, 2200.0), 'orthafsk': (1200.0, 2400.0)}


def chan_tilt(x, rng, snr, a, b, D, direction, span):
    cfg = dict(fm2.BASE)                      # pre-emphasis, FM noise, band 300-3000, no tilt
    n = len(x); fr = np.fft.rfftfreq(n, 1 / FS)
    # replicate fm2.chan with custom tilt: use fm2.chan on the untilted path by applying tilt inside via a wrapper
    f0, f1 = span
    u = np.clip((fr - f0) / (f1 - f0), 0, 1)
    att = D * (1 - u) if direction == 'low' else D * u       # dB attenuation per frequency
    g = 10 ** (-att / 20)
    y = x
    r0 = np.sqrt(np.mean(y ** 2))
    y = np.fft.irfft(np.fft.rfft(y) * (1j * fr / 1000.0), n); y *= r0 / np.sqrt(np.mean(y ** 2))
    ps = np.mean(y[a:b] ** 2)
    y = np.fft.irfft(np.fft.rfft(y) * g, n)
    F = np.fft.rfft(rng.normal(0, 1, n)) * (fr / 1000.0)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, n); nb *= np.sqrt(ps / 10 ** (snr / 10) / np.mean(nb ** 2))
    y = y + nb
    Dm = np.zeros_like(fr, dtype=complex); Dm[1:] = 1000.0 / (1j * fr[1:])
    y = np.fft.irfft(np.fft.rfft(y) * Dm, n)
    return np.fft.irfft(np.fft.rfft(y) * fm.bpf(fr, 300, 3000), n)


def trial_match(args):
    mode, snr, seed, D, direction = args
    rng = np.random.default_rng(seed)
    m = fm.MODES[mode]; dem = None
    if isinstance(m, int): x0 = S.modulate(S.frame_symbols(sim2.TXT), m)
    else:
        mod, dem = sim3.make_afsk(m[1], m[2]); x0 = mod(sim2.TXBITS)
    off = int(rng.integers(0, 2000)); a = off + 400
    x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
    y = chan_tilt(x, rng, snr, a, a + len(x0), D, direction, SPAN[mode])
    if isinstance(m, int):
        return [comp.run_rx(y, 'A', a)[0], comp.run_rx(y, 'Bq', a)[0]]
    sps = 40
    return [fm2.decode(y, m, range(0, sps, sps // 8), dem), None]


def pt_match(a):
    mode, D, direction, n = a
    seed0 = zlib.crc32(('%s%s%.1f' % (mode, direction, D)).encode())
    r = [trial_match((mode, fm2.FIXED[mode], seed0 + i, D, direction)) for i in range(n)]
    return mode, direction, D, n, sum(x[0] for x in r), (sum(x[1] for x in r) if r[0][1] is not None else -1)


def trial_bq(args):
    snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    x0 = S.modulate(S.frame_symbols(sim2.TXT), 300)
    off = int(rng.integers(0, 2000)); a = off + 400
    x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
    y = fm2.chan(x, rng, snr, cfg, a, a + len(x0))
    return [comp.run_rx(y, m, a)[0] for m in ('A', 'B', 'Bq')]


def pt_bq(a):
    name, cfg, snr, n = a
    seed0 = zlib.crc32(('bq%s%.1f' % (name, snr)).encode())
    r = np.array([trial_bq((snr, seed0 + i, cfg)) for i in range(n)])
    return name, snr, n, r.sum(0).tolist(), int(((r[:, 1] != r[:, 2])).sum()), int((r[:, 1] & ~r[:, 2]).sum()), int((~r[:, 1] & r[:, 2]).sum())


if __name__ == '__main__':
    kind, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    with Pool(7) as p, open(out, 'w') as f:
        if kind == 'match':
            f.write('mode,direction,D_db,trials,ok_A_or_afsk,ok_Bq\n')
            jobs = [(m, D, d, n) for m in SPAN for d in ('low', 'high') for D in (0, 1.5, 3, 4.5, 6, 8)]
            for r in p.imap_unordered(pt_match, jobs):
                f.write(','.join(map(str, r)) + '\n'); f.flush()
        else:
            cf = comp.cfgs()
            f.write('config,snr_db,trials,ok_A,ok_B,ok_Bq,B_neq_Bq,B_only,Bq_only\n')
            jobs = [('baseline', cf['baseline'], 4.0, n), ('baseline', cf['baseline'], 5.0, n),
                    ('low_atten_6dB', cf['low_atten_6dB'], 8.0, n), ('low_atten_6dB', cf['low_atten_6dB'], 9.0, n),
                    ('band_500-2500', cf['band_500-2500'], 5.0, n), ('band_500-2500', cf['band_500-2500'], 6.0, n),
                    ('high_atten_6dB', cf['high_atten_6dB'], 8.0, n)]
            for r in p.imap_unordered(pt_bq, jobs):
                f.write('%s,%.1f,%d,%d,%d,%d,%d,%d,%d\n' % (r[0], r[1], r[2], *r[3], r[4], r[5], r[6])); f.flush()
