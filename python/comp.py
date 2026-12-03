#!/usr/bin/env python3
"""SDTMF-300 receiver channel compensation experiment (offline). Transmitted signal is UNCHANGED Rev 0.5.
Receivers (all blind: 8 start offsets, CRC accept, fixed symbol grid, no timing tracking):
  A   existing: argmax of tone energy in each group (control)
  B   preamble known-tone amplitudes -> weighted LINEAR fit of dB amplitude vs frequency (all 8 tones), Rician likelihood detector
  Bq  same with QUADRATIC fit
  C   per-tone amplitude from the preamble; unobserved 750 Hz interpolated in dB between 450 and 1050; Rician likelihood
  O   oracle: per-tone amplitude measured from the noiseless frame through the same channel (upper bound, not realisable)
Frame location for B/Bq/C: per offset, the position maximising the fraction of tone energy that falls in the expected tones of
the 20 known acquisition+sync symbols (gain-independent score). Noise power: pooled mean energy of unexpected tones in those 20 symbols.
Detector: for each tone, LL = ln I0(2 a r / s2) - a^2 / s2 (a = estimated signal amplitude, r = |Goertzel|, s2 = noise energy); the low and
high group decisions are independent argmax. Gains clamped at -15 dB.
Acquisition success is recorded separately: some offset's chosen start lies within sps/4 of the true start.
usage: python3 comp.py fixed <trials> <out.csv> | sweep <trials> <out.csv>"""
import sys, zlib
import numpy as np
from scipy.special import ive
from multiprocessing import Pool
import sdtmf05 as S
import sim2, fm, fm2

FS = S.FS
TXT = sim2.TXT
SPS = S.BAUD[300]
PRE = S.ACQ + S.SYNC
TONES = np.array(S.LOW + S.HIGH, float)
BANK = S._bank(SPS)
EXP = [(s >> 2, 4 + (s & 3)) for s in PRE]            # expected tone indices of each preamble symbol


def energies(y, o):
    k = (len(y) - o) // SPS
    w = y[o:o + k * SPS].reshape(k, SPS)
    return np.abs(w @ BANK.T) ** 2                    # k x 8 (energy)


def locate(E):
    k = len(E)
    n = len(PRE)
    sc = np.zeros(k - n + 1)
    tot = E.sum(1)
    for j, (l, h) in enumerate(EXP):
        sc += ((E[:, l] + E[:, h]) / np.maximum(tot, 1e-30))[j:k - n + 1 + j]
    return int(sc.argmax()), sc.max()


def estimate(E, i, mode):
    """returns amplitude per tone (8,), noise energy s2"""
    n = len(PRE)
    sig = [[] for _ in range(8)]
    noi = []
    for j, (l, h) in enumerate(EXP):
        e = E[i + j]
        sig[l].append(e[l]); sig[h].append(e[h])
        noi += [e[t] for t in range(8) if t not in (l, h)]
    s2 = max(np.mean(noi), 1e-30)
    cnt = np.array([len(s) for s in sig])
    a2 = np.array([max(np.mean(s) - s2, 0.02 * s2) if len(s) else np.nan for s in sig])
    a = np.sqrt(a2)
    ref = np.nanmax(a)
    db = 20 * np.log10(a / ref)
    if mode in ('B', 'Bq'):
        ok = cnt > 0
        deg = 1 if mode == 'B' else 2
        p = np.polyfit(TONES[ok] / 1000.0, db[ok], deg, w=np.sqrt(cnt[ok]))
        db = np.polyval(p, TONES / 1000.0)
    elif mode == 'C':
        ok = cnt > 0
        db = np.interp(TONES, TONES[ok], db[ok])
    db = np.minimum(db - db.max(), 0)
    db = np.maximum(db, -15.0)
    return ref * 10 ** (db / 20), s2


def decide(E, amp, s2):
    r = np.sqrt(E)
    x = 2 * amp * r / s2
    ll = np.log(ive(0, x) + 1e-300) + x - amp ** 2 / s2
    return list(4 * ll[:, :4].argmax(1) + ll[:, 4:].argmax(1))


def run_rx(y, mode, a_true, oracle_amp=None):
    got = False; acq = False
    for o in range(0, SPS, SPS // 8):
        E = energies(y, o)
        if mode == 'A':
            syms = list(4 * E[:, :4].argmax(1) + E[:, 4:].argmax(1))
            acq = True
        else:
            i, _ = locate(E)
            if abs(o + i * SPS - a_true) <= SPS // 4: acq = True
            if mode == 'O':
                amp, s2 = oracle_amp
            else:
                amp, s2 = estimate(E, i, mode)
            syms = decide(E[i:], amp, s2)
        if any(isinstance(f, tuple) and f[2] == TXT for f in S.parse(syms)):
            got = True; break
    return got, acq


def oracle(x, a, cfg):
    """amplitudes from noiseless frame through the channel at true alignment; s2 from a quiet-noise run is unneeded: use 1e-3 of tone energy"""
    rng = np.random.default_rng(1)
    y = fm2.chan(x, rng, 100.0, cfg, a, a + len(x) - 1100)
    E = energies(y, a % SPS)
    i = a // SPS if a % SPS == 0 else (a - a % SPS) // SPS
    syms = S.frame_symbols(TXT)
    sig = [[] for _ in range(8)]
    for j, s in enumerate(syms):
        sig[s >> 2].append(E[i + j, s >> 2]); sig[4 + (s & 3)].append(E[i + j, 4 + (s & 3)])
    amp = np.array([np.sqrt(np.mean(s)) for s in sig])
    return amp, None


MODES = ('A', 'B', 'Bq', 'C', 'O')


def trial(args):
    snr, seed, cfg = args
    rng = np.random.default_rng(seed)
    x0 = S.modulate(S.frame_symbols(TXT), 300)
    off = int(rng.integers(0, 2000)); a = off + 400
    x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
    y = fm2.chan(x, rng, snr, cfg, a, a + len(x0))
    res = {}
    orc = None
    for m in MODES:
        if m == 'O':
            amp, _ = oracle(x, a, cfg)
            E = energies(y, a % SPS)
            # noise energy from a noise-only region of the received buffer (known silent start region)
            s2 = max(np.mean(E[:max(1, (a - 2 * SPS) // SPS)]) * 8 / 8, 1e-30) if a > 3 * SPS else None
            if s2 is None: s2 = np.mean(E) * 0.05
            orc = (amp, s2)
        res[m] = run_rx(y, m, a, orc)
    return res


def point(args):
    name, cfg, snr, n = args
    seed0 = zlib.crc32(('%s%.1f' % (name, snr)).encode())
    tot = {m: [0, 0] for m in MODES}
    for i in range(n):
        r = trial((snr, seed0 + i, cfg))
        for m in MODES:
            tot[m][0] += r[m][0]; tot[m][1] += r[m][1]
    return name, snr, n, tot


def cfgs():
    c = {'baseline': {}}
    for t in (3, 6, 9, 12): c['low_atten_%ddB' % t] = dict(tilt=-t)
    for t in (3, 6, 9, 12): c['high_atten_%ddB' % t] = dict(tilt=t)
    c['band_400-2700'] = dict(band=(400, 2700))
    c['band_500-2500'] = dict(band=(500, 2500))
    c['FM7_B_like_no_dropout'] = dict(tilt=6, band=(500, 2500))
    return {k: dict(fm2.BASE, **v) for k, v in c.items()}


if __name__ == '__main__':
    kind, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    cf = cfgs()
    if kind == 'fixed':
        jobs = [(k, v, 7.0, n) for k, v in cf.items()]
    else:
        jobs = [(k, cf[k], float(s), n) for k in ('baseline', 'low_atten_6dB', 'band_500-2500') for s in range(3, 15)]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('config,snr_db,trials,' + ','.join('%s_ok,%s_acq' % (m, m) for m in MODES) + '\n')
        for name, snr, nn, tot in p.imap_unordered(point, jobs):
            f.write('%s,%.1f,%d,' % (name, snr, nn) + ','.join('%d,%d' % tuple(tot[m]) for m in MODES) + '\n'); f.flush()
