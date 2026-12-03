#!/usr/bin/env python3
"""SDTMF Rev 0.5 reference framer + modem (offline, floating point). No radio, no audio device.
Profile 0 (no FEC), compression 0 (raw) and 1 (packed 7-bit). Version nibble 1 as in Rev 0.5.
usage: python3 sdtmf05.py selftest | sim"""
import sys
import numpy as np

FS = 48000
LOW = (450, 750, 1050, 1350)
HIGH = (1650, 1950, 2250, 2550)
BAUD = {75: 640, 150: 320, 300: 160}          # samples per symbol at 48 kHz
ACQ = [0x0, 0xF] * 8
SYNC = [0xF, 0xA, 0xD, 0xE]


def crc8(d):
    c = 0
    for b in d:
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 255 if c & 128 else (c << 1) & 255
    return c


def crc16(d):
    c = 0xFFFF
    for b in d:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


def pack7(s):
    bits = ''.join(format(ord(ch), '07b') for ch in s)
    bits += '0' * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


def unpack7(p, n):
    bits = ''.join(format(b, '08b') for b in p)
    if len(bits) < 7 * n or any(c == '1' for c in bits[7 * n:]):
        raise ValueError('bad packed payload/padding')
    return ''.join(chr(int(bits[7 * i:7 * i + 7], 2)) for i in range(n))


def nibbles(bs):
    out = []
    for b in bs:
        out += [b >> 4, b & 15]
    return out


def frame_symbols(text, seq=0, ftype=0, force=None):
    n = len(text)
    assert n <= 128 and all(ord(c) < 128 for c in text)
    raw = text.encode('ascii')
    pk = pack7(text) if n else b''
    if force == 1 or (force is None and n and len(pk) < len(raw)):
        comp, pay = 1, pk              # strictly shorter only; ties use lowest ID
    else:
        comp, pay = 0, raw
    hdr = bytes([0x10 | ftype, seq & 255, comp, n, len(pay)])      # FEC nibble 0
    body = hdr + pay
    return ACQ + SYNC + nibbles(hdr) + nibbles([crc8(hdr)]) + nibbles(pay) + nibbles(crc16(body).to_bytes(2, 'big'))


def modulate(syms, baud, gain=0.4):
    sps = BAUD[baud]
    ph_l = ph_h = 0.0
    out = np.empty(len(syms) * sps)
    t = np.arange(sps) / FS
    for i, s in enumerate(syms):
        fl, fh = LOW[s >> 2], HIGH[s & 3]
        out[i * sps:(i + 1) * sps] = gain * (np.sin(ph_l + 2 * np.pi * fl * t) + np.sin(ph_h + 2 * np.pi * fh * t))
        ph_l = (ph_l + 2 * np.pi * fl * sps / FS) % (2 * np.pi)      # phase continuous per oscillator
        ph_h = (ph_h + 2 * np.pi * fh * sps / FS) % (2 * np.pi)
    return out


def _bank(sps):
    n = np.arange(sps)
    return np.array([np.exp(-2j * np.pi * f * n / FS) for f in LOW + HIGH])


def demod_at(x, start, baud):
    """hard symbol decisions from sample offset `start`; returns symbols, confidence"""
    sps = BAUD[baud]
    k = (len(x) - start) // sps
    if k <= 0:
        return [], []
    w = x[start:start + k * sps].reshape(k, sps)
    e = np.abs(w @ _bank(sps).T) ** 2                   # k x 8 tone energies
    l, h = e[:, :4], e[:, 4:]
    return list(4 * l.argmax(1) + h.argmax(1)), []


def parse(syms):
    """search a symbol stream for ACQ+SYNC then decode; returns list of (seq,type,text) or reasons"""
    res = []
    pat = ACQ[-4:] + SYNC                                # tolerate loss of early acquisition symbols
    i = 0
    while i + len(pat) <= len(syms):
        if syms[i:i + len(pat)] != pat:
            i += 1
            continue
        j = i + len(pat)
        if j + 12 > len(syms):
            res.append('short header'); break
        hb = bytes((syms[j + 2 * k] << 4) | syms[j + 2 * k + 1] for k in range(6))
        hdr, hc = hb[:5], hb[5]
        if crc8(hdr) != hc:
            res.append('hdrcrc fail'); i += 1; continue
        ver, ftype = hdr[0] >> 4, hdr[0] & 15
        seq, enc, n, m = hdr[1], hdr[2], hdr[3], hdr[4]
        fec, comp = enc >> 4, enc & 15
        if ver != 1 or fec != 0 or comp > 1 or not (0 <= m <= n <= 128) or (comp == 0 and m != n) \
           or (comp == 1 and m != -(-7 * n // 8)) or (n == 0 and comp != 0):
            res.append('header rejected'); i += 1; continue
        c0 = j + 12
        if c0 + 2 * m + 4 > len(syms):
            res.append('short frame'); i += 1; continue
        pb = bytes((syms[c0 + 2 * k] << 4) | syms[c0 + 2 * k + 1] for k in range(m + 2))
        pay, c = pb[:m], int.from_bytes(pb[m:], 'big')
        if crc16(hdr + pay) != c:
            res.append('crc16 fail'); i = c0; continue
        try:
            txt = pay.decode('ascii') if comp == 0 else unpack7(pay, n)
        except ValueError:
            res.append('payload invalid'); i = c0; continue
        res.append((seq, ftype, txt))
        i = c0 + 2 * m + 4
    return res


def receive(x, baud, step_div=8):
    sps = BAUD[baud]
    for off in range(0, sps, max(1, sps // step_div)):
        s, _ = demod_at(x, off, baud)
        r = [f for f in parse(s) if isinstance(f, tuple)]
        if r:
            return r
    return []


def selftest():
    ok = True
    def chk(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print('%-34s %s%s' % (name, 'ok' if good else 'FAIL ', '' if good else '  got %s want %s' % (got, want)))
    def hx(s): return ''.join('%X' % v for v in s)
    chk('crc8 check', '%02X' % crc8(b'123456789'), 'F4')
    chk('crc16 check', '%04X' % crc16(b'123456789'), '29B1')
    chk('AB packed payload', pack7('AB').hex(), '8308')
    chk('AB auto-selected is RAW (tie rule)', hx(frame_symbols('AB')), '0F0F0F0F0F0F0F0F' + 'FADE' + '1000000202' + '%02X' % crc8(bytes([0x10,0,0,2,2])) + '4142' + '%04X' % crc16(bytes([0x10,0,0,2,2,0x41,0x42])))
    s = frame_symbols('AB', force=1)
    chk('AB frame (forced packed)', hx(s), '0F0F0F0F0F0F0F0F' + 'FADE' + '1000010202' + '7D' + '8308' + '202F')
    chk('AB symbols', len(s), 40)
    s = frame_symbols('A')
    chk('A frame (raw)', hx(s), '0F0F0F0F0F0F0F0F' + 'FADE' + '1000000101' + '20' + '41' + '4870')
    chk('A symbols', len(s), 38)
    s = frame_symbols('')
    chk('empty frame', hx(s), '0F0F0F0F0F0F0F0F' + 'FADE' + '1000000000' + '32' + '1556')
    chk('max frame symbols', len(frame_symbols('A' * 128)), 36 + 2 * 112)
    chk('max frame, 7-bit text only', len(frame_symbols('\x7f' * 128)), 260)
    for b in (75, 150, 300):
        for txt in ('', 'A', 'AB', 'CQ CQ DE TEST', 'x' * 128):
            x = np.concatenate([np.zeros(777), modulate(frame_symbols(txt, seq=5), b), np.zeros(400)])
            r = receive(x, b)
            chk('loopback %3d baud %r' % (b, txt[:8]), [f[2] for f in r], [txt])
    # padding must be zero
    bad = list(frame_symbols('AB'))
    print('result:', 'ALL PASS' if ok else 'FAILURES')
    return ok


def sim():
    rng = np.random.default_rng(1)
    txt = 'CQ CQ CQ DE TEST ' * 7
    txt = txt[:128]
    print('frame error rate vs SNR (white Gaussian noise in 300-3000 Hz, ideal channel); 200 frames each')
    print('SNR is signal power / noise power in that band')
    print('%6s' % 'SNRdB' + ''.join('%12s' % ('%d baud' % b) for b in (75, 150, 300)))
    sig = {b: modulate(frame_symbols(txt), b) for b in (75, 150, 300)}
    for snr in (0, 2, 4, 6, 8, 10, 12, 14):
        row = '%6d' % snr
        for b in (75, 150, 300):
            x0 = sig[b]
            p = np.mean(x0 ** 2)
            bw = 2700.0
            n0 = p / 10 ** (snr / 10) / (bw)              # noise PSD such that power in 2.7 kHz = p/snr
            sigma = np.sqrt(n0 * FS / 2)                   # white noise over 0..FS/2 has power sigma^2; scale below
            fails = 0
            for _ in range(200):
                off = int(rng.integers(0, 2000))
                x = np.concatenate([np.zeros(off), x0, np.zeros(300)])
                noise = rng.normal(0, 1, len(x))
                # band-limit the noise to 300..3000 Hz via FFT mask, then scale to wanted power
                F = np.fft.rfft(noise); fr = np.fft.rfftfreq(len(x), 1 / FS)
                F[(fr < 300) | (fr > 3000)] = 0
                nb = np.fft.irfft(F, len(x))
                nb *= np.sqrt(p / 10 ** (snr / 10) / np.mean(nb ** 2))
                r = receive(x + nb, b)
                if not (len(r) == 1 and r[0][2] == txt):
                    fails += 1
            row += '%11.1f%%' % (fails / 2)
        print(row, flush=True)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'selftest':
        sys.exit(0 if selftest() else 1)
    elif len(sys.argv) > 1 and sys.argv[1] == 'sim':
        sim()
    else:
        print(__doc__)
