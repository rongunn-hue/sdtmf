import os, sys, time, termios, select
import glob
P = (sorted(glob.glob("/dev/serial/by-id/*AIOC*-if00")) or ["AIOC-not-found"])[0]
fd = os.open(P, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, a)
def rd(s):
    b = b''; t = time.time()
    while time.time() - t < s:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            try: b += os.read(fd, 4096)
            except BlockingIOError: pass
    return b
rd(0.3)
for c in sys.argv[2:]:
    os.write(fd, c.encode() + b'\n'); print(rd(float(sys.argv[1])).decode(errors='replace').replace('\r', '').strip()); 
