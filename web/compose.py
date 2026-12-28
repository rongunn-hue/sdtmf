"""Compose side (STAGE 3, nothing here transmits): validate a message, cut it into frames, plan the bursts, estimate airtime.

Mirrors the AIOC firmware rules (fw/Src/addr.c and modem.c) and tools/sdtmf_addr.py:
  - frame text "DST DE SRC: slice", 128 characters at most, plain slicing (receivers just concatenate), spaces kept exactly,
    " DE SRC" appended to the LAST frame when it fits;
  - one M command carries up to MAX_FRAMES (4) frames and must fit the PTT limit: nfr*(292000//baud+100)+LEAD_MS+350 <= (12-1) s.
The server splits a long message into several bursts itself. Each burst is one M command; only the final burst should carry the
" DE SRC" signature (needs the small firmware change, stage 4). Until then the preview only reports what would happen.
"""
import re

MAX_CHARS = 128
MAX_FRAMES = 4         # frames per M/N command: the AIOC firmware limit (4 up to fw 0.8, 8 from fw 0.9); the server sets it from config tx_max_frames
PTT_MAX_SECONDS = 12
LEAD_MS = 600          # carrier-only key-up time before the tones (firmware command T<ms>, 100-2000); the server sets it from config tx_lead_ms
BROADCAST = ("CQ", "ALL")
CALL_RE = re.compile(r"^[A-Z0-9]{1,2}[0-9][A-Z]{1,4}(-([0-9]|1[0-5]))?$")


def valid_call(s):
    return len(s) <= 11 and bool(CALL_RE.match(s))


def valid_dst(s):
    return s in BROADCAST or valid_call(s)


def clean(text):
    """CR/LF/TAB -> one space each; printable ASCII only (anything else is an error). Spaces are kept exactly."""
    out = []
    for ch in text:
        if ch in "\r\n\t":
            out.append(" ")
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        else:
            raise ValueError("character %r is not printable ASCII" % ch)
    return "".join(out)


def prefix(dst, src):
    return "%s DE %s: " % (dst, src)


def frames_for(dst, src, body, sign_last=True):
    """List of frame texts for the whole message (as one transmission)."""
    room = MAX_CHARS - len(prefix(dst, src))
    if room < 8:
        raise ValueError("callsigns leave no room for text")
    parts = [body[i:i + room] for i in range(0, len(body), room)] or [""]
    out = [prefix(dst, src) + p for p in parts]
    tail = " DE " + src
    if sign_last and len(out[-1]) + len(tail) <= MAX_CHARS:
        out[-1] += tail
    return out


def airtime_ms(nframes, baud):
    """The firmware's own estimate for one M command."""
    return nframes * (292 * 1000 // baud + 100) + LEAD_MS + 350    # + key-up lead + 100 ms tail + 250 ms slack (firmware 0.8)


def frames_per_burst(baud):
    n = MAX_FRAMES
    while n > 1 and airtime_ms(n, baud) > PTT_MAX_SECONDS * 1000 - 1000:
        n -= 1
    return n


def plan(dst, text, src, baud=300):
    """Preview of what Send would do. Raises ValueError with a readable reason for a bad destination or text."""
    dst, src = dst.strip().upper(), src.upper()
    if not valid_dst(dst):
        raise ValueError("destination %r is not a callsign, CQ or ALL" % dst)
    if not valid_call(src):
        raise ValueError("source callsign %r is not valid" % src)
    body = clean(text)
    frames = frames_for(dst, src, body)
    per = frames_per_burst(baud)
    bursts = [len(frames[i:i + per]) for i in range(0, len(frames), per)]
    ms = sum(airtime_ms(n, baud) for n in bursts)
    return {"dst": dst, "src": src, "chars": len(body), "frames": len(frames), "bursts": bursts,
            "seconds": round(ms / 1000.0, 1), "signed": frames[-1].endswith(" DE " + src), "baud": baud, "frame_texts": frames}


def send_plan(dst, text, src, baud=300):
    """The exact commands a Send turns into: [(cmd, dst, body)], cmd "N" (no end signature) for every burst but the last, "M" for the
    last. Each body is the slice of the message that burst's frames carry, so the firmware cuts the same frames as frames_for()."""
    pl = plan(dst, text, src, baud)
    body = clean(text)
    room = MAX_CHARS - len(prefix(pl["dst"], pl["src"]))
    out, pos = [], 0
    for k, nfr in enumerate(pl["bursts"]):
        n = nfr * room
        part = body[pos:pos + n]
        pos += n
        out.append(("M" if k == len(pl["bursts"]) - 1 else "N", pl["dst"], part))
    return out


def summary(p):
    s = "%d character(s): %d frame(s)" % (p["chars"], p["frames"])
    s += " in %d burst(s) (%s)" % (len(p["bursts"]), "+".join(str(n) for n in p["bursts"])) if len(p["bursts"]) > 1 else " in 1 burst"
    s += ", about %.1f s on the air at %d baud" % (p["seconds"], p["baud"])
    s += ", ends DE %s" % p["src"] if p["signed"] else ", NO room for the end signature"
    return s
