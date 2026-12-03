#!/usr/bin/env python3
"""SDTMF vs Bell 202 AFSK noise sweep with receiver diagnostics. Offline simulation only.
usage: python3 sim2.py <trials> <out.csv> [quick]
Method: 128-char frame (CQ text, packed encoding, 260 symbols = 1040 bits, identical bits for both modems),
random start offset 0..1999 samples, 48 kHz, additive Gaussian noise brick-wall filtered to 300-3000 Hz and scaled per trial
so signal_ms / noise_ms = SNR. Signal power = mean square of the active waveform. Seed = fixed per (mode, snr)."""
import sys, zlib
import numpy as np
from multiprocessing import Pool
import sdtmf05 as S

FS = S.FS
TXT = ('CQ CQ CQ DE TEST ' * 8)[:128]
SYMS = S.frame_symbols(TXT)
TXBITS = np.array([int(c) for s in SYMS for c in format(s, '04b')], dtype=np.int8)


def afsk_mod(bits, gain=0.4):
    sps = 40
    ph = 0.0
    out = np.empty(len(bits) * sps)
    t = np.arange(sps) / FS
    for i, b in enumerate(bits):
        f = 1200 if b else 2200                                  # mark=1200 (1), space=2200 (0), Bell 202
        out[i * sps:(i + 1) * sps] = gain * 1.4142 * np.sin(ph + 2 * np.pi * f * t)
        ph = (ph + 2 * np.pi * f * sps / FS) % (2 * np.pi)
    return out


def afsk_bits(x, start):
    sps = 40
    k = (len(x) - start) // sps
    w = x[start:start + k * sps].reshape(k, sps)
    n = np.arange(sps)
    bank = np.array([np.exp(-2j * np.pi * f * n / FS) for f in (1200, 2200)])
    e = np.abs(w @ bank.T) ** 2
    return (e[:, 0] > e[:, 1]).astype(np.int8)


def bits_to_syms(b, ph):
    b = b[ph:]
    k = len(b) // 4
    return list((b[:4 * k].reshape(k, 4) @ np.array([8, 4, 2, 1])))


def classify(res):
    ok = [f for f in res if isinstance(f, tuple)]
    if any(f[2] == TXT for f in ok):
        return 'ok'
    if ok:
        return 'undetected'
    if 'crc16 fail' in res:
        return 'payload_crc'
    if 'hdrcrc fail' in res or 'header rejected' in res:
        return 'header'
    return 'no_sync'


def runs(err):
    out, c = [], 0
    for e in err:
        if e: c += 1
        elif c: out.append(c); c = 0
    if c: out.append(c)
    return out


def trial(args):
    mode, snr, seed = args
    rng = np.random.default_rng(seed)
    if mode == 'afsk':
        x0 = afsk_mod(TXBITS)
    else:
        x0 = S.modulate(SYMS, mode)
    p = np.mean(x0 ** 2)
    off = int(rng.integers(0, 2000))
    x = np.concatenate([np.zeros(off), x0, np.zeros(300)])
    F = np.fft.rfft(rng.normal(0, 1, len(x)))
    fr = np.fft.rfftfreq(len(x), 1 / FS)
    F[(fr < 300) | (fr > 3000)] = 0
    nb = np.fft.irfft(F, len(x))
    nb *= np.sqrt(p / 10 ** (snr / 10) / np.mean(nb ** 2))
    y = x + nb
    # genie statistics at the true start offset
    if mode == 'afsk':
        rb = afsk_bits(y, off)[:len(TXBITS)]
        biterr = int(np.sum(rb != TXBITS))
        be = rb != TXBITS
        sym_err = None
        nsym = None
        symerr_arr = None
    else:
        rs, _ = S.demod_at(y, off, mode)
        rs = np.array(rs[:len(SYMS)])
        ts = np.array(SYMS)
        symerr_arr = rs != ts
        sym_err = int(symerr_arr.sum())
        biterr = int(sum(bin(a ^ b).count('1') for a, b in zip(rs, ts)))
        be = None
    # blind receiver
    res = []
    if mode == 'afsk':
        for o in range(0, 40, 5):
            b = afsk_bits(y, o)
            for ph in range(4):
                res += S.parse(bits_to_syms(b, ph))
            if any(isinstance(f, tuple) and f[2] == TXT for f in res):
                break
    else:
        sps = S.BAUD[mode]
        for o in range(0, sps, sps // 8):
            s, _ = S.demod_at(y, o, mode)
            res += S.parse(s)
            if any(isinstance(f, tuple) and f[2] == TXT for f in res):
                break
    cls = classify(res)
    rl = runs(symerr_arr) if symerr_arr is not None else []
    byte_err = None
    if symerr_arr is not None:
        pr = symerr_arr[:len(symerr_arr) // 2 * 2].reshape(-1, 2)
        byte_err = int(pr.any(1).sum())
    return cls, biterr, sym_err, byte_err, max(rl) if rl else 0


def point(a):
    mode, snr, n = a
    seed0 = zlib.crc32(('%s%.1f' % (mode, snr)).encode())
    outs = [trial((mode, snr, seed0 + i)) for i in range(n)]
    cnt = {k: sum(o[0] == k for o in outs) for k in ('ok', 'no_sync', 'header', 'payload_crc', 'undetected')}
    nbits = len(TXBITS) * n
    ber = sum(o[1] for o in outs) / nbits
    ser = (sum(o[2] for o in outs) / (len(SYMS) * n)) if outs[0][2] is not None else float('nan')
    bye = (sum(o[3] for o in outs) / (len(SYMS) // 2 * n)) if outs[0][3] is not None else float('nan')
    mr = max(o[4] for o in outs)
    return (mode, snr, n, cnt['ok'], cnt['no_sync'], cnt['header'], cnt['payload_crc'], cnt['undetected'], ber, ser, bye, mr)


if __name__ == '__main__':
    n = int(sys.argv[1]); out = sys.argv[2]
    quick = len(sys.argv) > 3
    rngs = {75: np.arange(-4, 3.01, .5), 150: np.arange(-1, 5.01, .5), 300: np.arange(2, 9.01, .5), 'afsk': np.arange(2, 16.01, 1.0)}
    if quick:
        rngs = {75: [0.0], 150: [3.0], 300: [6.0], 'afsk': [8.0]}
    jobs = [(m, float(s), n) for m, r in rngs.items() for s in r]
    with Pool(7) as p, open(out, 'w') as f:
        f.write('mode,snr_db,trials,ok,no_sync,header,payload_crc,undetected,ber,ser,byte_err_rate,max_symbol_run\n')
        for r in p.imap_unordered(point, jobs):
            f.write(','.join(str(v) for v in r) + '\n'); f.flush()
