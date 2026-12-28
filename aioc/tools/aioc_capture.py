#!/usr/bin/env python3
"""Record the audio a local AIOC hears (firmware 0.10.0+, command A<seconds>).
   python3 aioc_capture.py SECONDS OUTBASE [host]     host = an ssh host name, to record on that machine (helper piped through ssh)
Writes OUTBASE_16k.wav (what the AIOC sent, 16 kHz) and OUTBASE_48k.raw (linearly interpolated back to 48 kHz s16, for tools/decode_raw.c).
The capture only copies the samples the decoder is already reading; nothing is transmitted. Lines are 'A<seq> <hex>'; a seq gap = dropped line (zero-filled)."""
import sys, os, time, glob, struct, wave, subprocess, textwrap
secs = int(sys.argv[1]); base = sys.argv[2]; host = sys.argv[3] if len(sys.argv) > 3 else None
HELPER = textwrap.dedent(r'''
import os, sys, time, termios, select, glob
secs = int(sys.argv[1])
fd = os.open(glob.glob("/dev/serial/by-id/*AIOC*-if00")[0], os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, a)
def pump(t):
    t0 = time.time()
    while time.time() - t0 < t:
        if select.select([fd], [], [], 0.05)[0]:
            try: sys.stdout.buffer.write(os.read(fd, 65536)); sys.stdout.flush()
            except BlockingIOError: pass
pump(0.3); os.write(fd, ("A%d\n" % secs).encode()); pump(secs + 3)
''')
if host:
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", host, "python3 - %d" % secs], input=HELPER.encode(), capture_output=True)
else:
    p = subprocess.run([sys.executable, "-c", HELPER, str(secs)], capture_output=True)
txt = p.stdout.decode(errors="replace").replace("\r", "")
lines = {}; end = None
for l in txt.split("\n"):
    if l.startswith("A") and " " in l and l[1:l.index(" ")].isdigit():
        s, h = l[1:].split(" ", 1)
        if len(h) == 256: lines[int(s)] = struct.unpack("<64h", bytes.fromhex(h)[0::1] if False else b"".join(bytes.fromhex(h[i:i+4])[::-1] for i in range(0, 256, 4)))
    elif l.startswith("CAP"): print(l)
if not lines: sys.exit("no audio lines received:\n" + txt[:400])
n = max(lines) + 1; miss = [i for i in range(n) if i not in lines]
s16 = []
for i in range(n): s16 += list(lines.get(i, (0,) * 64))
print("lines %d, missing %d, samples %d (%.2f s at 16 kHz)" % (n, len(miss), len(s16), len(s16) / 16000))
w = wave.open(base + "_16k.wav", "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(struct.pack("<%dh" % len(s16), *s16)); w.close()
up = []
for i in range(len(s16) - 1):
    a, b = s16[i], s16[i + 1]; up += [a, int(a + (b - a) / 3), int(a + 2 * (b - a) / 3)]
open(base + "_48k.raw", "wb").write(struct.pack("<%dh" % len(up), *up))
pk = max(abs(v) for v in s16); rms = (sum(v * v for v in s16) / len(s16)) ** 0.5
print("peak %d rms %.0f  -> %s_16k.wav, %s_48k.raw" % (pk, rms, base, base))
