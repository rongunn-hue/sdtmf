#!/usr/bin/env python3
"""Weak-signal comparison: original streaming receiver vs the small AIOC builds, same noisy audio for all.
usage: compare_small.py <dir with lib_*.so> [files per condition]"""
import sys, ctypes as C, multiprocessing as mp
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__import__('os').path.abspath(__file__)), '..', '..', '..', 'python'))
import numpy as np
import sdtmf05 as S, rsfec as F, sim2, fm2

D = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 200
V = ['orig8', 'small8', 'small4']
white = dict(fm2.BASE, pre=False, noise='white')
CFG = [('white noise 3 dB', 3.0, white, 2), ('white noise 4 dB', 4.0, white, 2), ('white noise 5 dB', 5.0, white, 2),
       ('white noise 4 dB', 4.0, white, 1), ('white noise 5 dB', 5.0, white, 1), ('white noise 6 dB', 6.0, white, 0),
       ('FM, low tones -6 dB', 8.0, dict(fm2.BASE, tilt=-6), 1), ('FM, 500-2500 Hz', 6.0, dict(fm2.BASE, band=(500, 2500)), 1),
       ('FM, 5 dropouts', 8.0, dict(fm2.BASE, drop=5), 2)]
libs = {}
def lib(v):
    if v not in libs:
        L = C.CDLL('%s/lib_%s.so' % (D, v))
        L.sdtmf_stream_init.argtypes = [C.c_void_p, C.c_int, C.c_int]
        L.sdtmf_stream_push.argtypes = [C.c_void_p, C.c_void_p, C.c_int, C.c_void_p, C.c_void_p]
        libs[v] = L
    return libs[v]
def decode(v, y):
    L = lib(v); st = C.create_string_buffer(65536); rx = C.create_string_buffer(512); used = C.c_int(); at = 0
    L.sdtmf_stream_init(st, 300, 1)
    while at < len(y):
        r = L.sdtmf_stream_push(st, y[at:].ctypes.data, len(y) - at, rx, C.byref(used)); at += used.value
        if r:
            if rx.value.decode('latin1') == sim2.TXT: return 1
    return 0
def one(job):
    i, seed = job; name, snr, cfg, t = CFG[i]
    rng = np.random.default_rng(5000 * i + seed)
    a = int(rng.integers(0, 2000)) + 400
    x0 = S.modulate(F.frame_fec(sim2.TXT, t), 300)
    x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
    y = np.ascontiguousarray(fm2.chan(x, np.random.default_rng(900000 + 5000 * i + seed), snr, cfg, a, a + len(x0)), dtype=np.float32)
    return i, [decode(v, y) for v in V]
if __name__ == '__main__':
    tot = np.zeros((len(CFG), len(V)), int)
    with mp.Pool(6) as p:
        for i, r in p.imap_unordered(one, [(i, s) for i in range(len(CFG)) for s in range(N)], chunksize=4):
            tot[i] += r
    print('%-24s %2s %s   (frames decoded of %d)' % ('condition', 't', ' '.join('%7s' % v for v in V), N))
    for i, (name, snr, cfg, t) in enumerate(CFG):
        print('%-24s %2d %s' % (name, t, ' '.join('%7d' % n for n in tot[i])))
    print('%-27s %s' % ('total', ' '.join('%7d' % n for n in tot.sum(0))))
