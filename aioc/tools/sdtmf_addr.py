#!/usr/bin/env python3
"""SDTMF text addressing convention (EXPERIMENT ONLY, decided 2026-12-09).

Every frame's text starts with   DST DE SRC: body        e.g.  N0AB DE N0XYZ: hello
Broadcast:                        CQ DE N0XYZ: body        (also ALL)
The last frame of a message gets " DE SRC" appended when it fits (end-of-transmission ID, my reading of Part 97, not legal advice).
Frames are at most 128 printable-ASCII characters (SDTMF_MAX_CHARS).

Usage:
    sdtmf_addr.py selftest
    sdtmf_addr.py build  DST "message text" [--src N0XYZ]        print the frames that would be sent (does NOT transmit)
    sdtmf_addr.py filter [--call N0XYZ] [--all]                  read RX lines on stdin, print the ones for me
    sdtmf_addr.py monitor [--call N0XYZ] [--all] [--port PATH]   same, live from the AIOC command port (read only, sends nothing)
"""
import re, sys, argparse, os, select, termios, time
import glob

MAX_CHARS = 128
MY_CALL = "N0XYZ"      # placeholder: give --src / --call
BROADCAST = ("CQ", "ALL")
PORT0 = (sorted(glob.glob("/dev/serial/by-id/*AIOC*-if00")) or ["AIOC-not-found"])[0]

CALL_RE = re.compile(r"^[A-Z0-9]{1,2}[0-9][A-Z]{1,4}(-([0-9]|1[0-5]))?$")      # e.g. N0XYZ, N0AB, N0XYZ-7
ADDR_RE = re.compile(r"^(\S+) DE (\S+): ?(.*)$", re.S)
RX_RE = re.compile(r"^RX seq=\d+.*?: ?(.*)$")


def valid_call(s):
    return bool(CALL_RE.match(s))


def valid_dst(s):
    return s in BROADCAST or valid_call(s)


def clean(text):
    """Frames carry printable ASCII only: CR/LF/TAB become single spaces (a frame is one line), anything else is rejected. Spaces are kept exactly."""
    out = []
    for ch in text:
        if ch in "\r\n\t":
            out.append(" ")
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        else:
            raise ValueError(f"character {ch!r} is not printable ASCII")
    return "".join(out)


def prefix(dst, src):
    return f"{dst} DE {src}: "


def build(dst, body, src=MY_CALL, max_chars=MAX_CHARS, sign_last=True):
    """Cut body into plain slices (no word wrapping; receivers concatenate the bodies), each frame 'DST DE SRC: slice' <= max_chars. Last frame ends ' DE SRC' if it fits."""
    dst, src = dst.upper(), src.upper()
    if not valid_dst(dst):
        raise ValueError(f"bad destination {dst!r}")
    if not valid_call(src):
        raise ValueError(f"bad source callsign {src!r}")
    body = clean(body)
    room = max_chars - len(prefix(dst, src))
    if room < 8:
        raise ValueError("callsigns leave no room for text")
    frames = [body[i:i + room] for i in range(0, len(body), room)] or [""]      # plain slices like the original modem: the word simply continues in the next frame
    out = [prefix(dst, src) + f for f in frames]
    tail = f" DE {src}"
    if sign_last and len(out[-1]) + len(tail) <= max_chars:
        out[-1] += tail
    return out


def parse(text):
    """Return (dst, src, body) or None if the text does not follow the convention."""
    m = ADDR_RE.match(text)
    if not m:
        return None
    dst, src, body = m.group(1).upper(), m.group(2).upper(), m.group(3)
    if not (valid_dst(dst) and valid_call(src)):
        return None
    return dst, src, body


def base(call):
    return call.split("-")[0]


def for_me(parsed, my_call=MY_CALL):
    """True if addressed to me (SSID ignored) or broadcast."""
    if parsed is None:
        return False
    dst = parsed[0]
    return dst in BROADCAST or base(dst) == base(my_call.upper())


def accept(text, my_call=MY_CALL, monitor_all=False):
    """Decide whether to show a decoded frame. Frames not following the convention are shown only in monitor-all mode."""
    if monitor_all:
        return True
    return for_me(parse(text), my_call)


def rx_text(line):
    """Text part of an AIOC 'RX seq=.. type=..: text' line, or None."""
    m = RX_RE.match(line.rstrip("\r\n"))
    return m.group(1) if m else None


def selftest():
    f = build("n0ab", "hello there", "n0xyz")
    assert f == ["N0AB DE N0XYZ: hello there DE N0XYZ"], f
    assert build("CQ", "")[0].startswith("CQ DE N0XYZ: ")
    long = ("lorem ipsum dolor sit amet " * 20).strip()
    fr = build("N0AB", long)
    assert len(fr) > 1 and all(len(x) <= MAX_CHARS for x in fr), [len(x) for x in fr]
    assert all(x.startswith("N0AB DE N0XYZ: ") for x in fr)
    assert "".join(x[len("N0AB DE N0XYZ: "):] for x in fr).removesuffix(" DE N0XYZ") == long      # plain slices: concatenate, no spaces added
    assert len(fr[0]) == MAX_CHARS                                                                    # cut at the limit, even mid-word
    assert build("N0AB", "x" * 300)[0].startswith("N0AB DE N0XYZ: xxx")
    assert all(len(x) <= MAX_CHARS for x in build("N0AB", "x" * 300))
    exact = "y" * (MAX_CHARS - len(prefix("N0AB", "N0XYZ")))
    assert len(build("N0AB", exact)[0]) == MAX_CHARS and not build("N0AB", exact)[0].endswith("DE N0XYZ")   # no room: no tail
    for bad in ("naw", "N0XYZ DE", "", "A"):
        try:
            build(bad, "x"); assert False, bad
        except ValueError:
            pass
    try:
        build("N0AB", "café"); assert False
    except ValueError:
        pass
    p = parse("N0AB DE N0XYZ: hello there DE N0XYZ")
    assert p == ("N0AB", "N0XYZ", "hello there DE N0XYZ"), p
    assert parse("hello") is None and parse("N0AB DE nonsense!: x") is None
    assert for_me(parse("N0XYZ DE N0AB: hi")) and for_me(parse("n0xyz-7 DE N0AB: hi"))
    assert for_me(parse("CQ DE N0AB: hi")) and for_me(parse("ALL DE N0AB: hi"))
    assert not for_me(parse("K1ABC DE N0AB: hi")) and not for_me(None)
    assert accept("garbage", monitor_all=True) and not accept("garbage")
    assert rx_text("RX seq=3 type=0 t=2 n=20 fixed=0 lane=1: N0XYZ DE N0AB: hi") == "N0XYZ DE N0AB: hi"
    assert rx_text("LVL dc=1 rms=2") is None
    print("selftest OK")


def monitor(port, my_call, monitor_all):
    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)         # read only: sends nothing, cannot key the radio
    a = termios.tcgetattr(fd); a[0] = a[1] = a[3] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    termios.tcsetattr(fd, termios.TCSANOW, a)
    buf = b""
    print(f"monitoring {port} as {my_call}{' (all frames)' if monitor_all else ''} - Ctrl-C to stop", file=sys.stderr)
    while True:
        r, _, _ = select.select([fd], [], [], 0.5)
        if not r:
            continue
        try:
            buf += os.read(fd, 4096)
        except BlockingIOError:
            continue
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            t = rx_text(line.decode(errors="replace"))
            if t is not None and accept(t, my_call, monitor_all):
                print(time.strftime("%H:%M:%S"), t, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["selftest", "build", "filter", "monitor"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--src", default=MY_CALL)
    ap.add_argument("--call", default=MY_CALL)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--port", default=PORT0)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "build":
        if len(a.args) != 2:
            ap.error("build needs DST and the message text")
        for i, f in enumerate(build(a.args[0], a.args[1], a.src), 1):
            print(f"{i}: {f}   ({len(f)} chars)")
    elif a.cmd == "filter":
        for line in sys.stdin:
            t = rx_text(line)
            if t is not None and accept(t, a.call, a.all):
                print(t)
    else:
        try:
            monitor(a.port, a.call, a.all)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
