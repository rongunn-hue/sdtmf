"""Parse the AIOC 'RX ...' lines and stitch frames into messages, one open message per sender.

Rules (decided with the user, 2026-12-10):
  - frame text follows the convention "DST DE SRC: body"; anything else is shown as its own message from "?".
  - frames from the same sender to the same destination are joined into one growing message ("receiving").
  - a body that ends with " DE <SRC>" closes the message ("complete") and the signature is removed.
  - the frame header seq is a running per-transmitter counter (modulo 256): a gap shows "[n frame(s) missing]" in the text,
    a repeated seq is ignored, a big jump (more than MAX_GAP) closes the old message and starts a new one.
  - no frame for QUIET seconds and no signature: the message is marked "incomplete" (possibly incomplete).
Pure functions and a small class: no I/O, no threads (the caller supplies the clock), so it is easy to test.
"""
import re, time

RX_RE = re.compile(r"^RX seq=(\d+) type=(\d+) t=(\d+) n=(\d+) fixed=(\d+) lane=(\d+): ?(.*)$", re.S)
HDR_RE = re.compile(r"^([A-Z0-9/-]{1,12}) DE ([A-Z0-9/-]{1,12}): ?(.*)$", re.S)
MAX_GAP = 8


def parse_rx(line):
    """AIOC receive line -> dict(seq, type, fixed, text) or None."""
    m = RX_RE.match(line.rstrip("\r\n"))
    if not m:
        return None
    return {"seq": int(m.group(1)), "type": int(m.group(2)), "fixed": int(m.group(5)), "text": m.group(7)}


def parse_text(text):
    """'DST DE SRC: body' -> (dst, src, body) or None."""
    m = HDR_RE.match(text)
    return (m.group(1), m.group(2), m.group(3)) if m else None


class Stitcher:
    def __init__(self, mycall, quiet=60.0, clock=time.time):
        self.mycall = mycall.upper()
        self.quiet = quiet
        self.clock = clock
        self.msgs = []          # every message, in order of first frame
        self.open = {}          # src -> message still receiving
        self._id = 0

    def to_me(self, dst):
        return dst in ("CQ", "ALL") or dst.split("-")[0] == self.mycall.split("-")[0]       # SSID ignored

    def _new(self, src, dst, now):
        self._id += 1
        m = {"id": self._id, "src": src, "dst": dst, "text": "", "frames": 0, "state": "receiving",
             "t0": now, "t_last": now, "last_seq": None, "gaps": 0, "to_me": self.to_me(dst)}
        self.msgs.append(m)
        return m

    def _close(self, m, state):
        m["state"] = state
        if self.open.get(m["src"]) is m:
            del self.open[m["src"]]

    def feed(self, seq, text, now=None):
        """One decoded frame. Returns the message that changed, or None (duplicate)."""
        now = self.clock() if now is None else now
        p = parse_text(text)
        if p is None:                                   # not following the convention: its own message
            m = self._new("?", "?", now)
            m["text"], m["frames"], m["state"], m["last_seq"] = text, 1, "complete", seq
            return m
        dst, src, body = p
        m = self.open.get(src)
        if m is not None and m["dst"] == dst and m["last_seq"] is not None:
            missing = (seq - m["last_seq"] - 1) % 256
            if seq == m["last_seq"]:
                return None                             # the same frame heard twice
            if missing > MAX_GAP:                       # sender restarted or we lost many: do not glue
                self._close(m, "incomplete")
                m = None
        elif m is not None:                             # same sender, new destination: the old one is over
            self._close(m, "incomplete")
            m = None
        if m is None:
            m = self._new(src, dst, now)
            self.open[src] = m
        else:
            missing = (seq - m["last_seq"] - 1) % 256
            if missing:
                m["text"] += "[%d frame(s) missing] " % missing
                m["gaps"] += missing
        sig = " DE " + src
        done = body.endswith(sig)
        m["text"] += body[:-len(sig)] if done else body
        m["frames"] += 1
        m["last_seq"] = seq
        m["t_last"] = now
        if done:
            self._close(m, "complete")
        return m

    def tick(self, now=None):
        """Mark messages that went quiet. Returns the list of messages that changed."""
        now = self.clock() if now is None else now
        changed = []
        for m in list(self.open.values()):
            if now - m["t_last"] >= self.quiet:
                self._close(m, "incomplete")
                changed.append(m)
        return changed
