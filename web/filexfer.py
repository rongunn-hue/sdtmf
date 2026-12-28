"""File transfer over the radio.  Sender: all numbered packets, then "which are missing?", resend only those.
A file is addressed to one callsign; only that station accepts and answers it.
Frames (the AIOC puts "<to> DE <from>: " in front of each; E and M also end with " DE <call>", data frames do not):
    #<id><idx><data>             id = transfer letter/digit; idx 00 = "<sha256 12 hex> <size> <name>", idx 01.. = base85 pieces
    Data packets are sent BLOCK at a time as ONE message: each is padded to exactly the text room of a frame, so the firmware cuts
    the message back into the same packets. Every packet has its own preamble and checksum and is received (or lost) on its own.
    E<id><round>/<last>          sender: that was everything, what is missing?
    M<id><round> <idx ...>       receiver: resend these      M<id><round> -   = file complete and checked
Receiving happens only if the config has "file_receive": true; the receiver then arms itself just long enough to answer."""
import base64, hashlib, os, queue, re, secrets, string, threading, time

import compose

MAX_BYTES = 4096
BLOCK = 4               # packets per transmission (one key-up)
ROUNDS = 20
PAD = ":"               # fills a packet to full size; not a base85 character and never in a safe file name
HEAD = r"^RX .*?: (\S+) DE (\S+): "              # destination, source
F_RE = re.compile(HEAD + r"#([0-9A-Za-z])([0-9a-f]{2})(.+)$")
E_RE = re.compile(HEAD + r"E([0-9A-Za-z])([0-9a-f])/([0-9a-f]{2}) DE \S+$")
M_RE = re.compile(HEAD + r"M([0-9A-Za-z])([0-9a-f]) (-|[0-9a-f]{2}(?: [0-9a-f]{2})*) DE \S+$")

def safe_name(name):
    n = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(str(name))).lstrip(".")
    return n[-30:] or "file.bin"


class FileXfer:
    def __init__(self, app, folder):
        self.app, self.folder = app, folder
        self.results, self.replies = queue.Queue(), queue.Queue()
        self.frame_lock, self.reply_lock = threading.Lock(), threading.Lock()
        self.cancel = threading.Event()
        self.sending = False
        self.recv_until = 0.0
        self.rx = {}                    # id -> {index: text}
        self.text = "idle"
        self.answering = False
        self.meter = None               # thread that reads the signal strength while a file is coming in
        self.burst, self.heard, self.quiet = [], [], 0
        self.meter_lock = threading.Lock()
        self.rms = 0                    # latest audio level from the AIOC (L1 lines)

    def busy(self):
        return self.sending or time.time() < self.recv_until

    # ---- signal strength of what is being received (logged per transmission)
    def _listen(self):
        while time.time() < self.recv_until and not self.sending:
            if not self.answering and self.app.tx.idle() and self.app.link is not None and self.app.aioc_up:
                with self.app.cmd_lock:
                    if not self.answering:
                        self.app.last_r_t = time.time()     # a reply waits until this reading is finished
                        self.app.link.send("R")
            time.sleep(0.3)
        self._heard_end()

    def _metering(self):
        if self.meter is None or not self.meter.is_alive():
            self.meter = threading.Thread(target=self._listen, daemon=True)
            self.meter.start()

    def on_rssi(self, rssi, noise):
        if time.time() >= self.recv_until:
            return
        if rssi > int(self.app.cfg.get("busy_threshold", 220)):
            with self.meter_lock:
                self.burst.append((time.time(), rssi, noise, self.rms))
                self.quiet = 0
        else:
            self.quiet += 1
            if self.quiet >= 2:                 # two quiet readings: the transmission is over and its last packet has been decoded
                self._heard_end()

    def _heard_end(self):
        with self.meter_lock:
            b, p = self.burst, self.heard
            self.burst, self.heard = [], []
        if b:
            r = [x[1] for x in b]
            self.app.log("transmit", "FILE: heard %.1f s, signal min %d avg %d max %d, noise avg %d, audio rms min %d avg %d max %d, packets %s" % (
                b[-1][0] - b[0][0], min(r), sum(r) // len(r), max(r), sum(x[2] for x in b) // len(b), min(x[3] for x in b), sum(x[3] for x in b) // len(b), max(x[3] for x in b), ",".join(map(str, p)) or "none"))

    def files(self):
        try:
            return sorted(os.listdir(self.folder), key=lambda n: os.path.getmtime(os.path.join(self.folder, n)), reverse=True)[:500]
        except OSError:
            return []

    def snapshot(self):
        return {"state": self.text, "sending": self.sending, "receive": bool(self.app.cfg.get("file_receive")), "files": self.files()}

    def say(self, text):
        self.text = text
        self.app.log("transmit", "FILE: " + text)
        self.app.push_status()

    # ---- every line from the AIOC comes through here; True = it was a file packet (keep it out of the chat window)
    def on_line(self, line):
        if line.startswith(("TX done", "ERR")):
            self.results.put(line)
            return False
        me = self.app.cfg["callsign"].upper()
        m = M_RE.match(line)
        if m:
            if m.group(1) == me:
                self.replies.put(m.groups()[1:])       # source, id, round, list
            return True
        m = F_RE.match(line)
        if m:
            if self.app.cfg.get("file_receive") and m.group(1) == me:
                self.recv_until = time.time() + 30.0
                got = self.rx.setdefault((m.group(2), m.group(3)), {})
                i, piece = int(m.group(4), 16), m.group(5).rstrip(PAD)
                if got.get(i, piece) != piece or time.time() - got.get("seen", time.time()) > 120:
                    got.clear()                          # same id, different or long-finished transfer
                got[i], got["seen"] = piece, time.time()
                self.heard.append(i)
                self._metering()
                self.say("receiving: %d packets so far" % sum(1 for k in got if isinstance(k, int)))
            return True
        m = E_RE.match(line)
        if m:
            if self.app.cfg.get("file_receive") and m.group(1) == me:
                self.recv_until = time.time() + 30.0
                self.answering = True
                threading.Thread(target=self._answer, args=m.groups()[1:], daemon=True).start()
            return True
        return False

    def _frame(self, to, text, sign=True):
        """Transmit one frame and wait until the AIOC says it has finished."""
        with self.frame_lock:
            while not self.results.empty():
                self.results.get()
            if not self.app._tx_send(("M" if sign else "N") + to + " " + text):
                return False
            try:
                if self.results.get(timeout=30).startswith("TX done"):
                    return True
            except queue.Empty:
                pass
            self.app._tx_send("X")
            return False

    # ---- sender
    def start(self, to, name, data):
        to = to.strip().upper()
        if to in ("CQ", "ALL") or not compose.valid_call(to):
            raise ValueError("enter the callsign to send the file to")
        if not self.app.aioc_up:
            raise ValueError("the AIOC is not connected")
        if not self.app.armed:
            raise ValueError("press ARM first")
        if self.sending or not self.app.tx.idle():
            raise ValueError("a transmission is already running")
        if not 0 < len(data) <= MAX_BYTES:
            raise ValueError("file must be 1 to %d bytes" % MAX_BYTES)
        self.sending = True
        self.cancel.clear()
        threading.Thread(target=self._send, args=(to, safe_name(name), data), daemon=True).start()

    def _stopped(self):
        return self.cancel.is_set() or not self.app.armed

    def _send(self, to, name, data):
        t0 = time.time()
        try:
            tid = secrets.choice(string.ascii_letters + string.digits)
            room = 128 - (len(to) + 4 + len(self.app.cfg["callsign"]) + 2)     # characters after "<to> DE <from>: " in a 128-character frame
            chunk = (room - 4) // 5 * 4                                        # "#<id><idx>" takes 4; base85 is 5 characters per 4 bytes
            frames = ["%s %d %s" % (hashlib.sha256(data).hexdigest()[:12], len(data), name)] + [base64.b85encode(data[i:i + chunk]).decode() for i in range(0, len(data), chunk)]
            last = len(frames) - 1
            want = list(range(last + 1))
            for rnd in range(1, ROUNDS + 1):
                for at in range(0, len(want), BLOCK):
                    if self._stopped():
                        return self.say("stopped")
                    self.app.arm_t = time.time()
                    block = want[at:at + BLOCK]
                    self.say("%s: round %d, sending packets %s (%d of %d this round)" % (name, rnd, ",".join(map(str, block)), at + len(block), len(want)))
                    texts = ["#%s%02x%s" % (tid, i, frames[i]) for i in block]
                    self._frame(to, "".join(t.ljust(room, PAD) for t in texts[:-1]) + texts[-1], sign=False)
                while not self.replies.empty():
                    self.replies.get()
                reply = None
                for _ in range(4):
                    if self._stopped():
                        return self.say("stopped")
                    self.app.arm_t = time.time()
                    self.say("%s: round %d, asking what is missing" % (name, rnd))
                    self._frame(to, "E%s%x/%02x" % (tid, rnd, last))
                    end = time.time() + 20.0
                    while reply is None and time.time() < end and not self._stopped():
                        try:
                            got_from, got_id, got_rnd, lst = self.replies.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        if got_from == to and got_id == tid and int(got_rnd, 16) == rnd:
                            reply = lst
                    if reply is not None:
                        break
                if reply is None:
                    return self.say("%s: FAILED, no answer from %s" % (name, to))
                if reply == "-":
                    return self.say("%s: SENT to %s and confirmed, %d bytes in %.0f s" % (name, to, len(data), time.time() - t0))
                want = [i for i in (int(x, 16) for x in reply.split()) if i <= last]
            self.say("%s: FAILED, still incomplete after %d rounds" % (name, ROUNDS))
        except (OSError, ValueError) as e:
            self.say("FAILED: %s" % e)
        finally:
            self.sending = False
            self.app.arm_t = time.time()
            self.app.push_status()

    # ---- receiver
    def _save(self, got, last, src):
        h = re.match(r"^([0-9a-f]{12}) (\d+) (\S+)$", got[0])
        data = base64.b85decode("".join(got[i] for i in range(1, last + 1)))
        if not h or hashlib.sha256(data).hexdigest()[:12] != h.group(1) or len(data) != int(h.group(2)):
            raise ValueError("checksum mismatch")
        os.makedirs(self.folder, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S_") + safe_name(h.group(3))
        with open(os.path.join(self.folder, name), "wb") as f:
            f.write(data)
        self.say("RECEIVED from %s: %s, %d bytes, checksum matches" % (src, name, len(data)))

    def _answer(self, src, tid, rnd, last_hex):
        if not self.reply_lock.acquire(blocking=False):
            return
        self._heard_end()
        try:
            last = int(last_hex, 16)
            got = self.rx.setdefault((src, tid), {})
            missing = [i for i in range(last + 1) if i not in got]
            if not missing and not got.get("saved"):
                try:
                    self._save(got, last, src)
                    got["saved"] = True
                except ValueError as e:                  # includes a bad base85 string: ask for everything again
                    self.say("file damaged (%s), asking again" % e)
                    got.clear()
                    missing = list(range(last + 1))
            time.sleep(0.3)                              # let the sender drop back to receive
            mine = not self.app.armed
            if mine:
                self.app.set_armed(True, "answering a file transfer")
            try:
                self._frame(src, "M%s%s %s" % (tid, rnd, " ".join("%02x" % i for i in missing[:12]) or "-"))
            finally:
                if mine:
                    self.app.set_armed(False, "file answer sent")
        except (OSError, ValueError) as e:
            self.say("could not answer: %s" % e)
        finally:
            self.answering = False
            self.reply_lock.release()
