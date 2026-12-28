#!/usr/bin/env python3
"""Generate reference data for the C SDTMF core test from the Python reference modem (python/). usage: python3 gen_ref.py <outdir>"""
import sys, os
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__import__('os').path.abspath(__file__)), '..', '..', '..', 'python'))
import numpy as np
import sdtmf05 as S, rs256, rsfec as F, sim2, comp, fm2
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
TXT = sim2.TXT
with open(out + '/frames.txt', 'w') as f:                       # name t text hexsymbols
    for name, text in (('empty', ''), ('A', 'A'), ('AB', 'AB'), ('cq', 'CQ CQ DE TEST'), ('seven', '\x7f' * 40), ('max', TXT)):
        for t in (0, 1, 2):
            f.write('%s %d %s %s\n' % (name, t, text.encode().hex() or '-', ''.join('%X' % s for s in F.frame_fec(text, t))))
for b in (300, 150, 75):                                         # modulator reference (t=1 frame)
    S.modulate(F.frame_fec(TXT, 1), b).astype('<f4').tofile('%s/mod%d.f32' % (out, b))
cfgs = [('awgn12', 12.0, dict(fm2.BASE, pre=False, noise='white'), 1), ('awgn12', 12.0, dict(fm2.BASE, pre=False, noise='white'), 2),
        ('awgn7', 7.0, dict(fm2.BASE, pre=False, noise='white'), 0), ('awgn6', 6.0, dict(fm2.BASE, pre=False, noise='white'), 1),
        ('awgn5', 5.0, dict(fm2.BASE, pre=False, noise='white'), 2),
        ('tilt_low3', 9.0, dict(fm2.BASE, tilt=-3), 1), ('tilt_low6', 11.0, dict(fm2.BASE, tilt=-6), 1),
        ('band500', 8.0, dict(fm2.BASE, band=(500, 2500)), 1), ('band500', 8.0, dict(fm2.BASE, band=(500, 2500)), 0),
        ('drop3', 8.5, dict(fm2.BASE, drop=3), 1), ('drop5', 8.5, dict(fm2.BASE, drop=5), 1), ('drop5', 8.5, dict(fm2.BASE, drop=5), 2)]
idx = open(out + '/noisy.txt', 'w'); n = 0
for name, snr, cfg, t in cfgs:
    for seed in range(8):
        rng = np.random.default_rng(1000 * n + seed)
        off = int(rng.integers(0, 2000)); a = off + 400
        x0 = S.modulate(F.frame_fec(TXT, t), 300)
        x = np.concatenate([np.zeros(a), x0, np.zeros(700)])
        y = fm2.chan(x, np.random.default_rng(seed + 77 * n), snr, cfg, a, a + len(x0))
        okA = F.decode_all(y, 'A', a); okB = F.decode_all(y, 'Bq', a)
        pa = int(okA[None] or okA[2.0]); pb = int(okB[None] or okB[2.0])
        fn = 'n%03d.f32' % (n * 8 + seed)
        y.astype('<f4').tofile(out + '/' + fn)
        idx.write('%s %s %d %d %d %d %d\n' % (fn, name, 300, t, len(y), pa, pb))
    n += 1
idx.close()
print('ok', out)
