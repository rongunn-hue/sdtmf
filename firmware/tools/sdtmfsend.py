#!/usr/bin/env python3
"""Feed a 48 kHz mono 16-bit WAV to the sdtmfrx.bin program on the F407 board (stands in for the AIOC). The board decodes it with the streaming
SDTMF receiver and stores the text as a NEW file on the SANDBOX card. No radio, no transmitter.
usage: python3 -I sdtmfsend.py <file.wav> [NAME.EXT] [baud=300] [comp=1] [rt]   (rt = real time: each chunk is sent at its 48 kHz schedule; default name name RX.TXT; an existing name is refused)"""
import os, sys, time, wave, struct, termios, select, zlib
P = '/dev/serial/by-id/usb-DevEBox_F407_F407_USB_serial_0001-if00'
w = wave.open(sys.argv[1], 'rb')
if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (48000, 1, 2): sys.exit('need 48 kHz mono 16-bit')
pcm = w.readframes(w.getnframes()); ns = len(pcm) // 2
name = (sys.argv[2] if len(sys.argv) > 2 else 'RX.TXT').upper(); nm, _, ex = name.partition('.')
baud = int(sys.argv[3]) if len(sys.argv) > 3 else 300; comp = int(sys.argv[4]) if len(sys.argv) > 4 else 1
rt = 'rt' in sys.argv[5:]
fd = os.open(P, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, a)
buf = b''
def pump(t):
    global buf
    r, _, _ = select.select([fd], [], [], t)
    if r:
        try: buf += os.read(fd, 4096)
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
os.write(fd, b'\x01R')
if wait(b'SEND RHDR\r\n', 20) is None: print('no SEND RHDR; board said:', buf.decode(errors='replace')); sys.exit(1)
os.write(fd, struct.pack('<III', ns, baud, comp) + (nm.ljust(8) + ex.ljust(3)).encode())
r = wait(b'RREADY', 20)
if r is None: print('board said:', buf.decode(errors='replace')); sys.exit(1)
pump(0.3); line = buf.split(b'\n')[0]; buf = buf[len(line) + 1:]; print('RREADY' + line.decode(errors='replace').strip())
t0 = time.time(); off = 0; log = b''; late = -1e9
while off < ns:
    k = min(2048, ns - off)
    if rt:
        while time.time() < t0 + off / 48000.0: time.sleep(0.0005)
    os.write(fd, pcm[off * 2:(off + k) * 2])
    r = wait(b'K\r\n', 10)
    if rt: late = max(late, time.time() - (t0 + (off + k) / 48000.0))
    if r is None: pump(0.5); print('no ack at sample', off, '; board said:', (log + buf).decode(errors='replace')); sys.exit(1)
    log += r; off += k
if rt: print('real-time mode: worst ack lateness vs the end of its chunk %.1f ms (negative = ack came before the chunk would have finished playing)' % (late * 1000))
print('sent %d samples (%.1f s of audio) in %.1f s' % (ns, ns / 48000, time.time() - t0))
r = wait(b'=== done', 30); out = (log + (r or buf)).replace(b'K\r\n', b'')
print(out.decode(errors='replace').strip())
