#!/usr/bin/env python3
"""Decode SDTMF Rev 0.5 frames (baseline, no FEC) from a 48 kHz WAV file and print or save the text. Reads a file only. Needs Python 3 and numpy.

usage: python3 sdtmf_decode.py IN.wav [-b auto|75|150|300] [-o OUT.txt] [-v] [--force]
  IN.wav   48 kHz, 16-bit WAV (mono; for stereo only the first channel is used)
  -b BAUD  75, 150, 300 or auto (default auto: try all three and keep the one that decodes the most frames)
  -o OUT   write the text to OUT (never overwritten unless --force); otherwise print it
  -v       list every frame found (sequence number, length, start offset)
Method: the signal is cut into symbol windows at 8 different start offsets; at each offset the strongest low and high tone give a symbol, the
sync pattern is searched, and a frame is accepted only if its header CRC-8 and payload CRC-16 pass. Frames found at any offset are merged,
ordered by sequence number (so more than 256 frames in one file are not supported), and duplicates are dropped. Exit status 1 if no frame decodes."""
import os, sys, wave, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import sdtmf05 as S


def decode(y, baud):
    sps = S.BAUD[baud]; found = {}
    for off in range(0, sps, sps // 8):
        syms, _ = S.demod_at(y, off, baud)
        for f in S.parse(syms):
            if isinstance(f, tuple) and (f[0], f[2]) not in found: found[(f[0], f[2])] = off
    return sorted(found.items())


def main():
    ap = argparse.ArgumentParser(description='SDTMF WAV -> text decoder (file only)')
    ap.add_argument('wav'); ap.add_argument('-b', default='auto', choices=('auto', '75', '150', '300'))
    ap.add_argument('-o', metavar='OUT.txt'); ap.add_argument('-v', action='store_true'); ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    if a.o and os.path.exists(a.o) and not a.force: sys.exit('refusing to overwrite ' + a.o + ' (use --force)')
    w = wave.open(a.wav, 'rb')
    if w.getframerate() != 48000 or w.getsampwidth() != 2: sys.exit('need a 48 kHz 16-bit WAV (got %d Hz, %d-bit)' % (w.getframerate(), 8 * w.getsampwidth()))
    y = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(float) / 32767
    if w.getnchannels() > 1: y = y[::w.getnchannels()]
    best, bb = [], None
    for b in ((75, 150, 300) if a.b == 'auto' else (int(a.b),)):
        r = decode(y, b)
        if len(r) > len(best): best, bb = r, b
    if not best: print('no frames decoded', file=sys.stderr); sys.exit(1)
    if a.v:
        for (seq, txt), off in best: print('frame seq %3d  %3d chars  offset %d' % (seq, len(txt), off), file=sys.stderr)
    text = ''.join(t for (_, t), _ in best)                                      # frames are plain 128-character slices: concatenate
    print('%d frame(s) at %d baud, %d characters' % (len(best), bb, len(text)), file=sys.stderr)
    if a.o: open(a.o, 'w').write(text + '\n'); print('written to ' + a.o, file=sys.stderr)
    else: print(text)


if __name__ == '__main__':
    main()
