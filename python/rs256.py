#!/usr/bin/env python3
"""Reed-Solomon over GF(256) for SDTMF experimental FEC (NOT part of Rev 0.5). Pure Python, offline reference.
Field: GF(2^8), primitive polynomial x^8+x^4+x^3+x^2+1 (0x11D), alpha = 2.
Code: shortened RS(n, n-nsym), n = k + nsym <= 255, generator g(x) = prod_{i=0}^{nsym-1} (x - alpha^i)   (first consecutive root 0).
Codeword byte order: message bytes first (highest-order coefficient first), then nsym parity bytes. Parity = remainder of m(x) x^nsym mod g(x).
Decoder: syndromes S_j = r(alpha^j); Berlekamp-Massey initialised with the erasure locator; Chien search; Forney; final syndrome re-check.
Corrects e errors and s erasures when 2e + s <= nsym. Returns (message, n_errors_found) or None on failure (never raises on bad input).
usage: python3 rs256.py selftest"""
import sys, random

EXP = [0] * 512
LOG = [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = _x; LOG[_x] = _i
    _x <<= 1
    if _x & 256: _x ^= 0x11D
for _i in range(255, 512): EXP[_i] = EXP[_i - 255]


def mul(a, b): return 0 if not a or not b else EXP[LOG[a] + LOG[b]]
def div(a, b):
    if not b: raise ZeroDivisionError
    return 0 if not a else EXP[(LOG[a] - LOG[b]) % 255]


def gen(nsym):
    g = [1]                                              # highest-order first
    for i in range(nsym):
        r = EXP[i]; ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c; ng[j + 1] ^= mul(c, r)
        g = ng
    return g


def encode(msg, nsym):
    assert len(msg) + nsym <= 255
    g = gen(nsym); rem = list(msg) + [0] * nsym
    for i in range(len(msg)):
        c = rem[i]
        if c:
            for j in range(1, len(g)): rem[i + j] ^= mul(g[j], c)
    return bytes(msg) + bytes(rem[len(msg):])


def peval(p, x):                                         # p highest-order first
    y = 0
    for c in p: y = mul(y, x) ^ c
    return y


def syndromes(r, nsym): return [peval(r, EXP[j]) for j in range(nsym)]


def decode(r, nsym, erasures=()):
    """r: received bytes (len k+nsym); erasures: indices into r (0 = first byte). Returns (message bytes, number of corrected positions) or None."""
    n = len(r)
    if n > 255 or n <= nsym: return None
    era = sorted(set(erasures))
    if any(not 0 <= e < n for e in era) or len(era) > nsym: return None
    r = list(r); S = syndromes(r, nsym)
    if not any(S): return bytes(r[:n - nsym]), 0
    pos = lambda i: n - 1 - i                              # power of x for byte index i
    # erasure locator, low-order first: prod (1 + X_k x)
    gam = [1]
    for e in era:
        X = EXP[pos(e)]; new = gam + [0]
        for j in range(len(gam)): new[j + 1] ^= mul(gam[j], X)
        gam = new
    lam, B, L, m, b = gam[:], gam[:], len(era), 1, 1
    for k in range(len(era), nsym):
        d = 0
        for j in range(min(L, len(lam) - 1) + 1): d ^= mul(lam[j], S[k - j])
        if d == 0: m += 1; continue
        T = lam[:]
        sh = [0] * m + B; ln = max(len(lam), len(sh)); lam = lam + [0] * (ln - len(lam)); sh += [0] * (ln - len(sh))
        c = div(d, b)
        lam = [lam[j] ^ mul(c, sh[j]) for j in range(ln)]
        if 2 * L <= k + len(era): B, L, b, m = T, k + 1 + len(era) - L, d, 1
        else: m += 1
    while len(lam) > 1 and lam[-1] == 0: lam.pop()
    deg = len(lam) - 1
    def lam_at(i):                                         # lam(X^-1), X = alpha^pos(i); GF(2) addition is XOR
        v = 0
        for j in range(deg + 1): v ^= mul(lam[j], EXP[(-pos(i) * j) % 255])
        return v
    locs = [i for i in range(n) if lam_at(i) == 0]
    if len(locs) != deg or deg < len(era) or any(e not in locs for e in era): return None
    # Omega = S(x) lam(x) mod x^nsym (low-order first)
    om = [0] * nsym
    for i in range(nsym):
        for j in range(min(i, deg) + 1): om[i] ^= mul(lam[j], S[i - j])
    for i in locs:
        X = EXP[pos(i)]; Xi = EXP[(-pos(i)) % 255]
        num = 0
        for j in range(nsym): num ^= mul(om[j], EXP[(-pos(i) * j) % 255])
        den = 0
        for j in range(1, deg + 1, 2): den ^= mul(lam[j], EXP[(-pos(i) * (j - 1)) % 255])
        if den == 0: return None
        r[i] ^= mul(X, div(num, den))                      # fcr = 0: e = X * Omega(X^-1) / lam'(X^-1)
    if any(syndromes(r, nsym)): return None
    return bytes(r[:n - nsym]), len(locs)


def selftest():
    ok = True
    def chk(name, got, want):
        nonlocal ok; g = got == want; ok &= g
        print('%-48s %s%s' % (name, 'ok' if g else 'FAIL', '' if g else '  got %r want %r' % (got, want)))
    # external vector: ISO/IEC 18004 (QR) 1-M "HELLO WORLD" data codewords and 10 error-correction codewords (same field and fcr=0)
    d = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
    chk('QR 1-M HELLO WORLD parity (external vector)', list(encode(d, 10)[16:]), [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])
    chk('generator nsym=2 is x^2+3x+2', gen(2), [1, 3, 2])
    chk('exp/log: alpha^8 = 0x1D', EXP[8], 0x1D)
    rnd = random.Random(7)
    for nsym in (2, 4, 8):
        for k in (1, 2, 14, 114, 128):
            bad = 0; cnt = 0
            for _ in range(300):
                msg = bytes(rnd.randrange(256) for _ in range(k)); cw = encode(msg, nsym); n = len(cw)
                e = rnd.randint(0, nsym // 2); s = rnd.randint(0, nsym - 2 * e)
                idx = rnd.sample(range(n), min(n, e + s)); er = idx[:min(len(idx), s)]; ee = idx[len(er):]
                r = bytearray(cw)
                for i in er: r[i] = rnd.randrange(256)           # erasure: value arbitrary (may even be unchanged)
                for i in ee: r[i] ^= rnd.randrange(1, 256)
                out = decode(bytes(r), nsym, er); cnt += 1
                if out is None or out[0] != msg: bad += 1
            chk('random 2e+s<=%d, k=%d (300)' % (nsym, k), bad, 0)
    # beyond the bound: must never return a wrong message that passes silently more than rarely; count
    for nsym in (2, 4):
        wrong = none = good = 0
        for _ in range(3000):
            msg = bytes(rnd.randrange(256) for _ in range(114)); cw = encode(msg, nsym); r = bytearray(cw)
            for i in rnd.sample(range(len(cw)), nsym // 2 + 1): r[i] ^= rnd.randrange(1, 256)
            out = decode(bytes(r), nsym)
            if out is None: none += 1
            elif out[0] == msg: good += 1
            else: wrong += 1
        print('beyond bound (t+1 errors), nsym=%d, 3000 trials: detected %d, miscorrected %d, (right %d)' % (nsym, none, wrong, good))
    print('result:', 'ALL PASS' if ok else 'FAILURES')
    return ok


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'selftest': sys.exit(0 if selftest() else 1)
    print(__doc__)
