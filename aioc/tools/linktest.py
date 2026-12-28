#!/usr/bin/env python3
"""One-line over-the-air test between two AIOCs: one on this machine, one on a second machine reached with ssh.
Usage: LINK_REMOTE=<ssh host> LINK_CALL=<your callsign> python3 linktest.py ...  (this transmits: you need a licence)
   python3 linktest.py out ["text"]     this AIOC sends, the remote one decodes, the result is printed here
   python3 linktest.py back ["text"]    the other way
Everything else (listening first, dry-run off/on, callsign, lead, reading the receiver) is done here.
The AIOC is always put back in dry run. Nothing is left on the remote machine (the helper is piped through ssh)."""
import os, sys, time, subprocess, textwrap

import glob
REMOTE, CALL = os.environ.get("LINK_REMOTE"), os.environ.get("LINK_CALL")
if not REMOTE or not CALL: sys.exit(__doc__)
def _port(host):
    cmd = "ls /dev/serial/by-id/*AIOC*-if00"
    if host == "remote":
        out = subprocess.run(["ssh", "-o", "BatchMode=yes", REMOTE, cmd], capture_output=True, text=True).stdout.split()
    else:
        out = sorted(glob.glob("/dev/serial/by-id/*AIOC*-if00"))
    if len(out) != 1: sys.exit("expected exactly one AIOC on %s, found %s" % (host, out))
    return out[0]
PORT = {"local": _port("local"), "remote": _port("remote")}

HELPER = textwrap.dedent(r'''
import os, sys, time, termios, select, json
port, mode, arg = sys.argv[1], sys.argv[2], sys.argv[3]
fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, a)
def rd(s, stop=None):
    b = b""; t = time.time()
    while time.time() - t < s:
        if select.select([fd], [], [], 0.05)[0]:
            try: b += os.read(fd, 4096)
            except BlockingIOError: pass
        if stop and stop.encode() in b: time.sleep(0.2); b += os.read(fd, 4096) if select.select([fd],[],[],0.1)[0] else b""; break
    return b.decode(errors="replace").replace("\r", "")
rd(0.3)
if mode == "listen":
    os.write(fd, b"L1\n"); t0 = time.time(); last = 0; buf = ""; out = []
    while time.time() - t0 < float(arg):
        if time.time() - last > 0.5: os.write(fd, b"R\n"); last = time.time()
        buf += rd(0.2)
        while "\n" in buf:
            l, buf = buf.split("\n", 1); l = l.strip()
            if l.startswith("RX seq"): print("DECODED:", l, flush=True)
            elif l.startswith("RSSI"): out.append(("R", l))
            elif l.startswith("LVL"): out.append(("L", l))
    os.write(fd, b"L0\n")
    rs = [int(x[1].split()[1]) for x in out if x[0] == "R" and x[1].split()[1].isdigit()]
    ls = []
    for x in out:
        if x[0] == "L":
            try: ls.append(int(x[1].split("rms=")[1].split()[0]))
            except Exception: pass
    print("RSSI max", max(rs) if rs else None, "idle", sorted(rs)[len(rs)//2] if rs else None, "| audio rms max", max(ls) if ls else None, flush=True)
else:   # send
    msg = arg
    for c in ("D1", "K@CALL@", "Q1", "H220", "T" + os.environ.get("AIOC_LEAD", "600"), "V" + os.environ.get("AIOC_LEVEL", "20"), "D0"):
        os.write(fd, c.encode() + b"\n"); rd(0.4)
    os.write(fd, ("M" + "CQ " + msg).encode() + b"\n")
    o = rd(12, stop="TX done")
    for l in o.split("\n"):
        if l.startswith(("channel", "TX start", "TX done", "ERR", "busy", "listen")): print("TX:", l.strip(), flush=True)
    os.write(fd, b"D1\n"); rd(0.5); print("TX: dry run restored", flush=True)
''')


def run(host, mode, arg, port):
    cmd = ["python3", "-", port, mode, str(arg)]
    if host == "remote":
        cmd = ["ssh", "-o", "BatchMode=yes", REMOTE] + ["python3 - %s %s %s" % (port, mode, "'%s'" % arg if mode == "send" else arg)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("out", "back"):
        print(__doc__); sys.exit(1)
    tx, rx = ("local", "remote") if sys.argv[1] == "out" else ("remote", "local")
    text = sys.argv[2] if len(sys.argv) > 2 else "SDTMF link test %s" % time.strftime("%H:%M:%S")
    t0 = time.time()
    global HELPER
    HELPER = HELPER.replace("@CALL@", CALL.upper()).replace('os.environ.get("AIOC_LEAD", "600")', repr(os.environ.get("AIOC_LEAD", "600"))).replace('os.environ.get("AIOC_LEVEL", "20")', repr(os.environ.get("AIOC_LEVEL", "20")))
    import threading
    res = {}
    r = run(rx, "listen", 14, PORT[rx])
    th = threading.Thread(target=lambda: res.__setitem__('r', r.communicate(HELPER, timeout=60)[0])); th.start()
    time.sleep(2.5)
    s = run(tx, "send", text, PORT[tx])
    sout = s.communicate(HELPER, timeout=60)[0]
    th.join(); rout = res['r']
    print("== %s -> %s : %r" % (tx, rx, text))
    print(sout.strip()); print("-- what %s heard:" % rx); print(rout.strip())
    print("RESULT:", "DECODED" if "DECODED:" in rout else "NOT decoded", "(%.0f s)" % (time.time() - t0))


main()
