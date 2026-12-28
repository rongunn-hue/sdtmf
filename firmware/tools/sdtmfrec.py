#!/usr/bin/env python3
"""Recorder mimic for the sdtmfrx.bin transmit path. Asks the ST (key T) to read a text file from the SANDBOX card, encode it as SDTMF frames and stream the
48 kHz 16-bit audio back over USB serial (paced at real time, like a DAC). This tool records that audio into a WAV, then decodes the WAV with the Python
reference receiver (sdtmf05.py, independent of the ST code) and writes the decoded text. NO radio, NO PTT: the audio only goes to this file.
usage: python3 -I sdtmfrec.py <out.wav> <out.txt> [CARDNAME.EXT=REV1.TXT] [baud=300] [fec=0] [pace_us=500]      (existing output files are never overwritten)"""
import os, sys, time, wave, struct, termios, select, zlib
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__import__('os').path.abspath(__file__)), '..', '..', 'python'))
import numpy as np
import sdtmf05 as S
P = '/dev/serial/by-id/usb-DevEBox_F407_F407_USB_serial_0001-if00'
outwav, outtxt = sys.argv[1], sys.argv[2]
name = (sys.argv[3] if len(sys.argv) > 3 else 'REV1.TXT').upper(); nm, _, ex = name.partition('.')
baud = int(sys.argv[4]) if len(sys.argv) > 4 else 300; fec = int(sys.argv[5]) if len(sys.argv) > 5 else 0
pace = int(sys.argv[6]) if len(sys.argv) > 6 else 500
for f in (outwav, outtxt):
    if os.path.exists(f): sys.exit('refusing to overwrite existing ' + f)
fd = os.open(P, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, a)
buf = b''
def pump(t):
    global buf
    r, _, _ = select.select([fd], [], [], t)
    if r:
        try: buf += os.read(fd, 65536)
        except BlockingIOError: pass
def wait(tok, secs):
    global buf
    t = time.time()
    while time.time() - t < secs:
        pump(0.05)
        if tok in buf:
            i = buf.index(tok) + len(tok); out = buf[:i]; buf = buf[i:]; return out
    return None
pump(0.5); buf = b''
os.write(fd, b'\x01T')
if wait(b'SEND THDR\r\n', 20) is None: sys.exit('no SEND THDR; board said: ' + buf.decode(errors='replace'))
os.write(fd, struct.pack('<III', baud, fec, pace) + (nm.ljust(8) + ex.ljust(3)).encode())
r = wait(b'TXSTART', 20)
if r is None: sys.exit('board said: ' + buf.decode(errors='replace'))
line = wait(b'\r\n', 5); info = line.decode().split(); n = int(info[0]); print('TXSTART', ' '.join(info))
textcrc = info[-1]
need = n * 2; t0 = time.time()
while len(buf) < need and time.time() - t0 < n / 48000 + 15: pump(0.1)
if len(buf) < need: sys.exit('only got %d of %d audio bytes' % (len(buf), need))
pcm, buf = buf[:need], buf[need:]
print('recorded %d samples (%.1f s of audio) in %.1f s' % (n, n / 48000, time.time() - t0))
end = wait(b'=== done', 20); print((end or buf).decode(errors='replace').strip())
with wave.open(outwav, 'xb') if False else wave.open(outwav, 'wb') as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000); w.writeframes(pcm)
y = np.frombuffer(pcm, '<i2').astype(float) / 32767
fr = S.receive(y, baud)
text = ''.join(f[2] for f in fr)
open(outtxt, 'x').write(text + '\n')
print('decoded %d frames, seqs %s, %d characters, crc32 %08x (ST said text crc %s)' % (len(fr), [f[0] for f in fr][:3] + ['...'] + [f[0] for f in fr][-2:], len(text), zlib.crc32(text.encode()) & 0xffffffff, textcrc))
