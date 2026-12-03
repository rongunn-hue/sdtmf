#!/usr/bin/env python3
"""Encode text as SDTMF Rev 0.5 frames into a 48 kHz mono 16-bit WAV file. Writes a file only: no audio device, no radio, nothing is transmitted.
Baseline profile only (no FEC). Needs Python 3 and numpy.

usage: python3 sdtmf_encode.py (-f TEXTFILE | -t "TEXT" | - ) -o OUT.wav [-b 75|150|300] [--gap S] [--lead S] [--tail S]
  -f FILE   read the text from FILE          -t TEXT   use TEXT        -   read the text from standard input
  -o OUT    output WAV (never overwritten unless --force)
  -b BAUD   75, 150 or 300 (default 300)
  --gap S   seconds of silence between frames (default 0; Rev 0.5 sec 11.2 allows frames back to back)
  --lead S  silence before the first frame (default 0.5)    --tail S  silence after the last frame (default 0.2)
  --force   overwrite OUT if it exists
Text is converted to plain ASCII (curly quotes and dashes become ' " -), runs of spaces become one space, line breaks (LF, CRLF->LF) are kept, and the text is cut into frames of 128 characters (a word may be split), numbered 0, 1, 2 ... (sequence number wraps at 256)."""
import os, sys, re, wave, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import sdtmf05 as S


def split_text(text):
    text = text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: '-', 0x2014: '-'})
    text = text.replace('\r\n', '\n').replace('\r', '\n')            # Unix newline (LF) is an ordinary character and is sent
    text = re.sub(r'[ \t\f\v]+', ' ', text)
    text = re.sub(r' ?\n ?', '\n', text).strip(' \n')
    bad = sorted({c for c in text if ord(c) > 127})
    if bad: sys.exit('non-ASCII characters not supported: ' + ' '.join(bad))
    msgs = [text[i:i + 128] for i in range(0, len(text), 128)]   # frames are exactly 128 characters (last one shorter); the receiver just concatenates
    return text, msgs


def main():
    ap = argparse.ArgumentParser(description='SDTMF text -> WAV encoder (file only, no transmission)')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('-f', metavar='TEXTFILE'); g.add_argument('-t', metavar='TEXT'); g.add_argument('-', dest='stdin', action='store_true')
    ap.add_argument('-o', required=True, metavar='OUT.wav'); ap.add_argument('-b', type=int, default=300, choices=(75, 150, 300))
    ap.add_argument('--gap', type=float, default=0.0); ap.add_argument('--lead', type=float, default=0.5); ap.add_argument('--tail', type=float, default=0.2)
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    if os.path.exists(a.o) and not a.force: sys.exit('refusing to overwrite ' + a.o + ' (use --force)')
    src = open(a.f, encoding='utf-8').read() if a.f else a.t if a.t is not None else sys.stdin.read()
    text, msgs = split_text(src)
    if not msgs: sys.exit('no text')
    gap = np.zeros(int(a.gap * S.FS))
    parts = [np.zeros(int(a.lead * S.FS))]
    for i, m in enumerate(msgs): parts += [S.modulate(S.frame_symbols(m, seq=i & 255), a.b), gap]
    parts.append(np.zeros(int(a.tail * S.FS)))
    x = np.concatenate(parts)
    x16 = np.round(x / np.max(np.abs(x)) * 0.8 * 32767).astype('<i2')              # peak at 80% of full scale
    with wave.open(a.o, 'wb') as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(S.FS); w.writeframes(x16.tobytes())
    print('%d characters, %d frame(s), %d baud, %.1f s of audio -> %s' % (len(text), len(msgs), a.b, len(x) / S.FS, a.o))


if __name__ == '__main__':
    main()
