#!/usr/bin/env python3
"""SDTMF web server, STAGE 1: no transmit path. Plain Python (standard library only).

  python3 server.py --init            create config.json (asks for the password; listens on 127.0.0.1 until you edit "listen")
  python3 server.py                   run with config.json
  python3 server.py --demo            feed simulated frames instead of the AIOC (no hardware needed)

Home page is open; everything else needs the one password. Many sessions may watch; one holds "control".
Stage 1 only READS the AIOC command port (see aioc.py). 
"""
import argparse, base64, getpass, hashlib, hmac, http.cookies, json, math, os, queue, re, secrets, socket, sys, threading, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import aioc, checks, compose, contacts, filexfer, k5, k5write, stitch, txq

BASE = os.path.dirname(os.path.abspath(__file__))
RESET_DELAY_S = 20      # wait this long after an EEPROM write before resetting the radio (V3 flash flush; 20 s verified 2026-12-23, immediate reset loses the write)
DEFAULTS = {"callsign": "N0CALL", "listen": "127.0.0.1", "port": 8080,
            "aioc_port": aioc.find_port("if00"),
            "log_dir": "logs", "log_days": 183, "quiet_seconds": 60, "password_hash": "",
            "radio_port": aioc.find_port("if02"), "poll_seconds": 5,
            "baud": 300, "contacts_file": "contacts.json", "expected_mhz": 146.490, "expected_bandwidth": "narrow", "expected_mod": "FM", "low_battery_raw": None,
            "arm_timeout_s": 600, "lbt_threshold": 220, "tx_lead_ms": 600, "tx_max_frames": 4,
            "file_receive": False, "file_gap_ms": 100, "rx_highpass_off": True, "log_traffic": False}
ITER = 200000


# ---------------------------------------------------------------- password
def make_hash(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER)
    return "pbkdf2$%d$%s$%s" % (ITER, base64.b64encode(salt).decode(), base64.b64encode(h).decode())


def check_hash(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it))
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:
        return False


# ---------------------------------------------------------------- state
CFG_WINDOW_S = 6.5      # the radio refuses to transmit for 6 s after each config command (hello / EEPROM read / write)
R_REPLY_S = 0.7         # the AIOC refuses a send while its own RSSI request is still waiting for the radio (reply or 0.5 s timeout)


def tx_wait_s(now, last_cfg_t, last_r_t):
    """Seconds to wait before an M/N command may be sent to the AIOC."""
    return max(0.0, last_cfg_t + CFG_WINDOW_S - now, last_r_t + R_REPLY_S - now)


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.st = stitch.Stitcher(cfg["callsign"], float(cfg["quiet_seconds"]))
        self.subs = []                 # one queue per open /events stream
        self.sessions = {}             # token -> {"n": number, "ip": ip}
        self.nsess = 0
        self.sse = {}                  # token -> open stream count
        self.control = None            # token holding control, or None
        self.contacts = contacts.Contacts(cfg["contacts_file"] if os.path.isabs(cfg["contacts_file"]) else os.path.join(BASE, cfg["contacts_file"]))
        self.aioc_up = False
        self.link = None               # aioc.AiocLink (set in main)
        self.radio = {"up": False}      # last read-only K5 snapshot
        self.rlink = None              # the ONE k5write.K5Writer on the radio port (poller and setting changes share it under rlock)
        self.rlock = threading.Lock()
        self.cmd_lock = threading.Lock()       # serialises the RSSI poll ('R') against M/N sends to the AIOC
        self.last_r_t = 0.0
        self.armed = False             # True only after the AIOC confirmed "dry run OFF" (D0); every other situation is disarmed (D1)
        self.arm_t = 0.0               # time of the last arm / send, for the inactivity timeout
        self.tx = txq.TxQueue(self._tx_send, lambda: self.armed, self.log, self.push_status, baud=int(cfg["baud"]))
        self.rssi = None               # (rssi, noise, glitch) from the AIOC `R`, None = no valid measurement
        self.level = None              # (rms dBFS, peak dBFS) from the AIOC `L1`
        self.fails = {}                # ip -> [count, locked_until]
        self.xfer = filexfer.FileXfer(self, os.path.join(BASE, "received"))
        self.logdir = cfg["log_dir"] if os.path.isabs(cfg["log_dir"]) else os.path.join(BASE, cfg["log_dir"])
        os.makedirs(self.logdir, exist_ok=True)
        self.purge_logs()

    def set_file_receive(self, on):
        """Takes effect at once and is written back to the config file, so it survives a restart."""
        with self.lock:
            with open(self.cfg_path) as f:
                saved = json.load(f)
            saved["file_receive"] = on
            with os.fdopen(os.open(self.cfg_path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(saved, f, indent=2)
            os.replace(self.cfg_path + ".tmp", self.cfg_path)
            self.cfg["file_receive"] = on
        self.log("transmit", "FILE: accept files %s" % ("ON" if on else "OFF"))
        self.push_status()

    def restart_server(self):
        """Disarm, then replace this process with a fresh copy of itself (same command line). Reopens both AIOC ports. Logins end."""
        time.sleep(0.5)                       # let the reply reach the browser
        try:
            self.xfer.cancel.set()
            if self.link is not None:
                self.set_armed(False, "server restart")
                time.sleep(0.3)
        finally:
            os.execv(sys.executable, sys.orig_argv)

    # ---- logs: plain text, one file per day and kind, old ones deleted after log_days
    # Lines that are not written to disk unless "log_traffic" is set: message text, file packets and the chatter of every transmission.
    NOISE = ("RX ", "AIOC: RX ", "AIOC: TX start", "AIOC: TX frame", "AIOC: TX done", "AIOC: channel clear", "AIOC: listen before talk:",
             "AIOC: busy (RSSI", "AIOC: gap ", "waiting ", "FILE: receiving", "FILE: heard")

    def log(self, kind, line):
        if not self.cfg.get("log_traffic") and (line.startswith(self.NOISE) or (line.startswith("FILE: ") and ": round " in line)):
            return
        now = datetime.now()
        try:
            with open(os.path.join(self.logdir, "%s-%s.log" % (kind, now.strftime("%Y-%m-%d"))), "a") as f:
                f.write("%s %s\n" % (now.strftime("%H:%M:%S"), line))
        except OSError:
            pass

    def purge_logs(self):
        limit = time.time() - float(self.cfg["log_days"]) * 86400
        for n in os.listdir(self.logdir):
            p = os.path.join(self.logdir, n)
            if n.endswith(".log") and os.path.isfile(p) and os.path.getmtime(p) < limit:
                os.remove(p)

    # ---- events to every open page
    def broadcast(self, name, data):
        msg = "event: %s\ndata: %s\n\n" % (name, json.dumps(data))
        with self.lock:
            for q in self.subs:
                q.put(msg)

    def status(self, token=None):
        with self.lock:
            holder = self.sessions.get(self.control, {}).get("n") if self.control else None
            mine = self.sessions.get(token, {}).get("n") if token else None
            return {"callsign": self.cfg["callsign"], "aioc": self.aioc_up, "control": holder, "me": mine,
                    "armed": self.armed, "tx": self.tx.snapshot(), "arm_timeout": self.cfg["arm_timeout_s"], "quiet": self.cfg["quiet_seconds"], "stage": 4,
                    "file": self.xfer.snapshot(), "radio": self.radio, "warnings": checks.warnings(self.radio, self.cfg),
                    "rssi": self.rssi, "level": self.level}

    def push_status(self):
        with self.lock:
            for q in self.subs:
                q.put("event: status\ndata: %s\n\n" % json.dumps(self.status(getattr(q, "token", None))))

    # ---- from the AIOC reader (or the demo)
    def on_aioc_state(self, ok):
        self.aioc_up = ok
        if ok and self.link is not None:                 # ask for the once-a-second audio level report
            threading.Timer(1.0, lambda: self.link.send("L1")).start()
            threading.Timer(1.5, self.tx_init).start()
        if not ok:
            self.rssi = self.level = None
            self.armed = False                           # a vanished AIOC can never be "armed"
            self.tx.cancel()
        self.log("traffic", "AIOC %s" % ("connected" if ok else "NOT CONNECTED"))
        self.push_status()

    RSSI_RE = re.compile(r"^RSSI (\d+) noise (\d+) glitch (\d+)")
    LVL_RE = re.compile(r"^LVL dc=(-?\d+) rms=(\d+) peak=(\d+)")

    def on_line(self, line):
        self.tx.on_line(line)
        if not (line.startswith("RSSI ") or line.startswith("LVL ")):     # every other AIOC reply goes to the transmit log (shows dry run vs live, ERR busy, PTT refused ...)
            self.log("transmit", "AIOC: " + line[:200])
        if line.startswith("dry run OFF"):
            self.armed = True
            self.push_status()
        elif line.startswith("dry run ON"):
            self.armed = False
            self.push_status()
        m = self.RSSI_RE.match(line)
        if m:
            r, n, g = int(m.group(1)), int(m.group(2)), int(m.group(3))
            self.rssi = None if (r, n, g) == (0, 127, 255) else (r, n, g)
            if self.rssi:
                self.xfer.on_rssi(r, n)
            return
        m = self.LVL_RE.match(line)
        if m:
            db = lambda v: round(20 * math.log10(max(v, 1) / 32768.0), 1)
            self.level = (db(int(m.group(2))), db(int(m.group(3))))
            self.xfer.rms = int(m.group(2))
            return
        if self.xfer.on_line(line):
            return
        r = stitch.parse_rx(line)
        if r is None:
            return
        with self.lock:
            m = self.st.feed(r["seq"], r["text"])
        self.log("traffic", "RX seq=%d type=%d fixed=%d: %s" % (r["seq"], r["type"], r["fixed"], r["text"]))
        if m is not None:
            self.broadcast("msg", m)

    def radio_loop(self):
        """Every poll_seconds: read-only K5 snapshot through the radio port + an RSSI request through the AIOC. Never writes the radio."""
        rl = self.rlink = k5write.K5Writer(self.cfg["radio_port"], self.cfg.get("radio_profile", "v1"))
        rl.backup_dir = os.path.join(BASE, "eeprom_backups")
        last = None
        while True:
            # While ARMED (or a job is queued / sending) the radio must not be talked to: the V3 firmware refuses to transmit for 6 s after every
            # hello / EEPROM command, and the AIOC answers an 'R' poll during a send with "ERR busy" (the queue reads that as a failure).
            paused = self.armed or not self.tx.idle() or self.xfer.busy()
            if paused and rl.fd is not None:
                # Do not hold the radio port open while nobody reads it: the AIOC stops processing radio replies (RSSI for listen-before-talk)
                # once the host's buffer is full. Reproduced 2026-12-26: failed at the 282nd reading with the port open and unread.
                with self.rlock:
                    rl.close()
            if not paused:
                try:
                    with self.rlock:
                        snap = rl.status()
                    snap["up"] = True
                    if self.cfg.get("rx_highpass_off"):
                        with self.rlock:
                            if rl.rx_highpass_off():
                                self.log("radio", "300 Hz high-pass filter switched off")
                except (OSError, TimeoutError, ValueError) as e:
                    rl.close()
                    snap = {"up": False, "error": str(e)[:80]}
                if snap.get("up") != self.radio.get("up"):
                    self.log("radio", "radio %s" % ("answering" if snap.get("up") else "NOT ANSWERING (%s)" % snap.get("error")))
                if snap.get("up"):
                    key = tuple(snap.get(k) for k in ("mhz", "mod", "bandwidth", "power", "squelch", "mic", "batsav", "tx_vfo"))
                    if key != last:
                        self.log("radio", "now %.5f MHz %s %s power %s squelch %s mic %s batsav %s txvfo %s" % key)
                        last = key
                self.radio = snap
                if self.link is not None and self.aioc_up:
                    with self.cmd_lock:
                        if self.tx.idle() and not self.xfer.busy():
                            self.last_r_t = time.time()
                            self.link.send("R")
            self.push_status()
            time.sleep(float(self.cfg["poll_seconds"]))

    def radio_plan(self, req):
        """Checked changes + a fresh read of the radio -> (writes, lines). Raises ValueError with a message for the user."""
        ch = k5write.check_change(req, float(self.cfg.get("freq_min", 144.0)), float(self.cfg.get("freq_max", 148.0)))
        if self.rlink is None:
            raise ValueError("radio link not started")
        if "power" in ch and self.rlink.profile != "v1":
            raise ValueError("power cannot be changed on this radio type yet (its power levels are encoded differently)")
        try:
            with self.rlock:
                s, v, off = self.rlink.current_blocks()
        except (OSError, TimeoutError):
            raise ValueError("radio not answering")
        writes, lines = k5write.plan(s, v, off, ch)
        return writes, lines

    def radio_apply(self, req):
        writes, lines = self.radio_plan(req)
        if not writes:
            raise ValueError("the radio already has those values")
        try:
            with self.rlock:
                res = self.rlink.apply(writes, restart=False)   # the V3 flushes its emulated EEPROM to flash ~seconds after a write; an immediate reset reboots with the OLD values (found 2026-12-23)
            threading.Timer(RESET_DELAY_S, self._delayed_reset).start()
        except (OSError, TimeoutError, RuntimeError) as e:
            self.log("radio", "CHANGE FAILED: %s (%s)" % ("; ".join(lines), e))
            raise ValueError("change failed: %s" % e)
        self.log("radio", "CHANGED by web: %s; verified; backup %s; %s" % ("; ".join(lines), os.path.basename(res["backup"]), "radio restart in %d s" % RESET_DELAY_S))
        return lines, res

    def _delayed_reset(self):
        try:
            with self.rlock:
                self.rlink._send(k5write.build_reset())
            self.log("radio", "radio RESTART sent (%d s after the write, so the new values are saved first)" % RESET_DELAY_S)
        except OSError as e:
            self.log("radio", "delayed restart FAILED: %s" % e)

    def radio_restart(self):
        if self.rlink is None:
            raise ValueError("radio link not started")
        with self.rlock:
            self.rlink._send(k5write.build_reset())
        self.log("radio", "radio RESTART requested from the web page")

    # ---- transmit path (the AIOC is always left in dry run = disarmed unless the control session arms it)
    def _tx_send(self, cmd):
        if self.link is None:
            return False
        if cmd[:1] in ("M", "N"):
            with self.cmd_lock:                                   # no 'R' poll can start while we wait / send
                rl = self.rlink
                w = tx_wait_s(time.time(), getattr(rl, "last_cfg_t", 0.0) if rl is not None else 0.0, self.last_r_t)
                if w > 0:
                    self.log("transmit", "waiting %.1f s for the radio's serial window / the RSSI poll to clear" % w)
                    time.sleep(w)
                return self.link.send_tx(cmd)
        return self.link.send_tx(cmd)

    def tx_init(self):
        """After every AIOC connect: dry run ON, my callsign, listen-before-talk on with the configured threshold (all safe settings)."""
        lead = min(2000, max(100, int(self.cfg.get("tx_lead_ms", 600))))
        compose.LEAD_MS = lead      # the burst planner must use the same lead the firmware will
        compose.MAX_FRAMES = min(8, max(1, int(self.cfg.get("tx_max_frames", 4))))     # 4 until the AIOC runs firmware 0.9 (then set tx_max_frames 8)
        for cmd in ("D1", "K" + self.cfg["callsign"].upper(), "Q1", "H%d" % int(self.cfg["lbt_threshold"]), "T%d" % lead):
            try:
                self._tx_send(cmd)
            except ValueError:
                self.log("transmit", "init command %r refused" % cmd)
            time.sleep(0.15)

    def set_armed(self, want, why="web"):
        if want:
            if not self.aioc_up:
                raise ValueError("the AIOC is not connected")
            if not self._tx_send("D0"):
                raise ValueError("could not reach the AIOC")
            end = time.time() + 2.0
            while not self.armed and time.time() < end:
                time.sleep(0.05)
            if not self.armed:
                self._tx_send("D1")
                raise ValueError("the AIOC did not confirm: is the transmit build flashed?")
            self.arm_t = time.time()
            self.log("transmit", "ARMED (%s)" % why)
        else:
            was = self.armed
            self.armed = False
            try:
                self._tx_send("D1")
            except ValueError:
                pass
            if not self.tx.idle():
                self.tx.cancel()
            if was:
                self.log("transmit", "DISARMED (%s)" % why)
        self.push_status()

    def tx_submit(self, dst, text):
        if not self.aioc_up:
            raise ValueError("the AIOC is not connected")
        if self.xfer.sending:
            raise ValueError("a file transfer is running")
        self.arm_t = time.time()
        return self.tx.submit(dst, text, self.cfg["callsign"])

    def check_arm_timeout(self, now=None):
        if self.armed and (now or time.time()) - self.arm_t > float(self.cfg["arm_timeout_s"]) and self.tx.idle() and not self.xfer.sending:
            self.set_armed(False, "no activity for %s s" % self.cfg["arm_timeout_s"])

    def tick_loop(self):
        while True:
            time.sleep(1.0)
            self.check_arm_timeout()
            with self.lock:
                changed = self.st.tick()
            for m in changed:
                self.broadcast("msg", m)

    # ---- sessions and control
    def new_session(self, ip):
        with self.lock:
            self.nsess += 1
            tok = secrets.token_urlsafe(24)
            self.sessions[tok] = {"n": self.nsess, "ip": ip}
        return tok

    def end_session(self, tok):
        with self.lock:
            self.sessions.pop(tok, None)
            held = self.control == tok
            if held:
                self.control = None
        if held and self.armed:
            self.set_armed(False, "control holder logged out")
        self.push_status()

    def has_control(self, tok):
        with self.lock:
            return tok is not None and tok == self.control

    def take_control(self, tok):
        with self.lock:
            moved = self.control is not None and self.control != tok
            if tok in self.sessions:
                self.control = tok
        self.log("transmit", "control -> session %s" % self.sessions.get(tok, {}).get("n"))
        if moved and self.armed:
            self.set_armed(False, "control moved to another session")
        self.push_status()

    def stream_closed(self, tok):
        with self.lock:
            self.sse[tok] = max(0, self.sse.get(tok, 1) - 1)
            left = self.sse[tok] == 0 and self.control == tok
            if left:                                            # the holder left: control is released
                self.control = None
        if left and self.armed:
            self.set_armed(False, "control holder disconnected")
        self.push_status()


APP = None

HOME = """<!doctype html><meta charset=utf-8><title>SDTMF</title><meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:monospace;max-width:60ch;margin:3em auto;padding:0 1em">
<h2>@HOST@</h2><p>SDTMF server is up.</p>%s
<form method=post action=/login><p>Password: <input type=password name=pw autofocus> <button>Log in</button></p></form></body>"""

HOME = HOME.replace("@HOST@", re.sub(r"[^A-Za-z0-9._-]", "", socket.gethostname()))

PAGE = r"""<!doctype html><meta charset=utf-8><title>SDTMF</title><meta name=viewport content="width=device-width,initial-scale=1">
<style>
body{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:14px;margin:0;background:#fafafa;color:#111}
#wrap{width:100ch;max-width:100%;margin:0 auto;padding:6px}
#bar{position:sticky;top:0;z-index:5;border:1px solid #888;background:#fff;padding:4px 6px;white-space:pre-wrap}
#bar{line-height:22px}#bar button{line-height:16px;height:20px;padding:0 6px;font-size:13px;vertical-align:top;margin-top:1px}
details.sec{margin:6px 0}details.sec>summary{cursor:pointer;font-weight:bold;padding:2px 0;list-style-position:inside}.new{color:#b00}
.bad{color:#b00;font-weight:bold}.ok{color:#060}
h3{margin:10px 0 2px;font-size:14px}
pre{margin:0;border:1px solid #888;background:#fff;padding:4px 6px;height:18em;overflow-y:auto;overflow-x:hidden;white-space:pre-wrap;word-break:break-word}
button,input,textarea{font-family:inherit;font-size:inherit}
.box{border:1px solid #888;background:#fff;padding:4px 6px;max-height:14em;overflow-y:auto}
.row{white-space:pre-wrap;word-break:break-word;margin:1px 0}
#nav{margin:8px 0;display:flex;flex-wrap:wrap;gap:8px}#nav button{padding:6px 14px;font-weight:bold}
body.solo #nav{display:none}body:not(.solo) details.sec:not(#s_radio):not(#s_comp):not(#s_tome){display:none}
pre#all,pre#txq,#tome,#contacts,#frecvlist{overflow-y:scroll}
#tome,#contacts{height:14em;max-height:none}#frecvlist{height:12em;border:1px solid #888;padding:2px 6px}
body.solo #tome{height:calc(100vh - 9em)}body.solo #contacts{height:calc(100vh - 15em)}body.solo #frecvlist{height:calc(100vh - 17em)}
body.solo #wrap{width:auto}body.solo details.sec{display:none}body.solo details.sec.shown{display:block}
body.solo details.sec>summary{list-style:none;pointer-events:none}
body.solo .shown pre#all{height:calc(100vh - 9em)}body.solo .shown .box{max-height:none}
</style><div id=wrap>
<script>if(new URLSearchParams(location.search).has("only"))document.body.classList.add("solo")</script>
<div id=bar>connecting...</div>
<div id=nav></div>
<details class=sec id=s_all open><summary>ALL TRAFFIC, BY SENDER</summary><label><input type=checkbox id=capture> Capture</label><pre id=all></pre></details>
<details class=sec id=s_tome open><summary>TO ME (my callsign, CQ, ALL): Reply starts a message to the sender <span id=tnew class=new></span></summary><div id=tome class=box></div></details>
<details class=sec id=s_comp open><summary>COMPOSE and SEND</summary>
<div class=box style="max-height:none">To: <input id=to size=14 maxlength=11 list=cl placeholder="CQ, ALL or call"> <datalist id=cl></datalist>
<textarea id=txt rows=4 maxlength=1500 style="display:block;width:calc(100% - 8px);margin:4px 0"></textarea>
<pre id=prev style="height:auto;min-height:1.3em">0 packets</pre>
<button id=send title="Needs control. While DISARMED the AIOC only simulates the send (dry run).">Send</button> <button id=txcancel>Cancel / abort</button> <span id=smsg></span>
<pre id=txq style="height:auto;min-height:1.3em;max-height:10em">nothing sent</pre></div></details>
<details class=sec id=s_file open><summary>FILE TRANSFER</summary>
<div class=box style="max-height:none"><label><input type=checkbox id=faccept> Accept files sent to this station</label> <span id=amsg></span><br>
Send a file over the radio (up to 4096 bytes; needs control and ARM):<br>
To: <input id=fto size=12 maxlength=11 list=cl placeholder="callsign"> <input type=file id=ffile> <button id=fsend>Send file</button> <button id=fstop>Stop</button> <span id=fmsg></span>
<pre id=fstate style="height:auto;min-height:1.3em">idle</pre><div id=frecv></div></div></details>
<details class=sec id=s_cont><summary>CONTACTS (shared by every session; only saved when you press Save)</summary>
<div id=contacts class=box></div>
<div class=box style="max-height:none">Call <input id=cc size=12 maxlength=11> Name <input id=cn size=18 maxlength=40> Notes <input id=cnote size=30 maxlength=200>
<button id=csave>Save</button> <span id=cmsg></span></div>
</details>
<details class=sec id=s_radio><summary>RADIO</summary><pre id=radio style="height:8em"></pre>
<div class=box style="max-height:none"><b>Change radio settings</b> (needs control; blank = leave alone; fill in everything you want, Apply writes it all and restarts the radio once)<br>
Squelch 0-9 <input id=rsq size=2> Mic 0-4 <input id=rmic size=2> Freq MHz <input id=rmhz size=9>
Bandwidth <select id=rbw><option value="">-<option>narrow<option>wide</select> Power <select id=rpw><option value="">-<option>low<option>mid<option>high</select>
<button id=rprev>Preview</button> <button id=rapply disabled>Apply</button> <button id=rrestart>Restart radio</button> <button id=srestart>Restart server</button><pre id=rmsg style="height:3.5em"></pre></div></details>
</div><script>
const msgs=new Map();let st={};
function fmt(m){const t=new Date(m.t0*1000).toLocaleTimeString();
 const s=m.state=="receiving"?" (receiving...)":m.state=="incomplete"?" (possibly incomplete)":"";
 return "["+t+"] to "+m.dst+s+": "+m.text;}
// Capture switch: what arrives (or is sent) while it is off is left out of this window for good. File packets never come here at all.
const load=k=>new Set(JSON.parse(localStorage.getItem(k)||"[]")),keep=(k,v)=>localStorage.setItem(k,JSON.stringify([...v].slice(-2000)));
let capon=localStorage.getItem("sdtmf_capture")!=="0",kept=load("sdtmf_kept"),hidden=load("sdtmf_hidden");
const rkey=m=>"r"+m.id+"@"+m.t0,skey=m=>"s"+m.t0,sentlist=()=>(st.tx||{}).sent||[];
function taken(k){if(!capon&&!kept.has(k)&&!hidden.has(k)){hidden.add(k);keep("sdtmf_hidden",hidden);}return !hidden.has(k);}
function render(){
 const by={};for(const m of msgs.values()){if(taken(rkey(m)))(by[m.src]=by[m.src]||[]).push(m);}
 const a=[];for(const src of Object.keys(by)){a.push("== "+src+" ==");for(const m of by[src])a.push(fmt(m));}
 const mine=sentlist().filter(m=>taken(skey(m)));
 if(mine.length){a.push("== sent by me ==");for(const m of mine)a.push("["+new Date(m.t0*1000).toLocaleTimeString()+"] to "+m.dst+": "+m.text);}
 const all=document.getElementById("all");const bot=all.scrollTop+all.clientHeight>=all.scrollHeight-4;
 all.textContent=a.join("\n");if(bot)all.scrollTop=all.scrollHeight;
 renderTome();}
const $=id=>document.getElementById(id);
function mk(tag,txt){const e=document.createElement(tag);if(txt!=null)e.textContent=txt;return e}
let tseen=0;
function compose_to(call){
 const w=(solo&&window.opener&&!window.opener.closed)?window.opener:window,d=w.document;
 if(solo&&w===window)d.getElementById("s_comp").classList.add("shown");
 d.getElementById("s_comp").open=true;d.getElementById("to").value=call;
 d.getElementById("to").dispatchEvent(new w.Event("input"));w.focus();d.getElementById("txt").focus();}
const solo=new URLSearchParams(location.search).get("only");
if(solo&&$(solo))$(solo).classList.add("shown");
function tnew(n){const o=$("s_tome").open;if(o)tseen=n;$("tnew").textContent=(!o&&n>tseen)?"["+(n-tseen)+" new]":"";}
document.querySelectorAll("details.sec").forEach(d=>{
 if(solo){if(d.id===solo){d.open=true;document.title="SDTMF "+d.querySelector("summary").firstChild.textContent.trim();}return;}
 const names={s_all:"All traffic",s_cont:"Contacts",s_file:"File transfer"};
 if(names[d.id]){const b=mk("button",names[d.id]);b.id="b_"+d.id;b.title="Opens in its own window";
  b.onclick=()=>{if(d.id==="s_tome"){tseen=tomeN;b.textContent=names[d.id];}
   window.open("/app?only="+d.id,"sdtmf_"+d.id,"popup,width=900,height=600");};
  $("nav").appendChild(b);}
 const v=localStorage.getItem("sdtmf_"+d.id);if(v!==null)d.open=v==="1";
 d.addEventListener("toggle",()=>{localStorage.setItem("sdtmf_"+d.id,d.open?"1":"0");if(d.id==="s_tome")tnew(tomeN);});});
let tomeN=0;
function renderTome(){const d=$("tome");const bot=d.scrollTop+d.clientHeight>=d.scrollHeight-4,at=d.scrollTop;d.textContent="";tomeN=0;
 for(const m of msgs.values()){if(!m.to_me)continue;tomeN++;
  const r=mk("div");r.className="row";
  r.appendChild(mk("span","["+new Date(m.t0*1000).toLocaleTimeString()+"] ("+m.src+"/"+m.dst+"): "+m.text+" "));
  const b=mk("button","Reply");b.onclick=()=>{compose_to(m.src);};r.appendChild(b);d.appendChild(r);}
 d.scrollTop=bot?d.scrollHeight:at;tnew(tomeN);}
async function post(url,obj){const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(obj)});let j={};try{j=await r.json()}catch(e){}return j;}
let pt=null;function preview(){clearTimeout(pt);pt=setTimeout(async()=>{
 if(!$("to").value.trim()&&!$("txt").value){$("prev").textContent="0 packets";return;}
 const j=await post("/api/preview",{dst:$("to").value,text:$("txt").value});
 $("prev").textContent=j.ok?j.frames.length+(j.frames.length===1?" packet":" packets"):"Cannot send: "+(j.error||"?");},250);}
$("to").oninput=preview;$("txt").oninput=preview;
function rch(){const c={},n=(id)=>$(id).value.trim();
 if(n("rsq")!=="")c.squelch=parseInt(n("rsq"),10);if(n("rmic")!=="")c.mic=parseInt(n("rmic"),10);
 if(n("rmhz")!=="")c.mhz=n("rmhz");if(n("rbw"))c.bandwidth=n("rbw");if(n("rpw"))c.power=n("rpw");return c;}
["rsq","rmic","rmhz","rbw","rpw"].forEach(i=>$(i).addEventListener("input",()=>{$("rapply").disabled=true;}));
$("rprev").onclick=async()=>{const j=await post("/api/radio/preview",{changes:rch()});
 $("rmsg").textContent=j.ok?(j.blocks?j.lines.join("\n")+"\n(not applied yet)":"the radio already has those values"):"Cannot change: "+(j.error||"?");$("rapply").disabled=!(j.ok&&j.blocks);};
$("rapply").onclick=async()=>{if(!confirm("Write these changes to the radio and restart it?"))return;$("rapply").disabled=true;
 const j=await post("/api/radio/apply",{changes:rch()});
 $("rmsg").textContent=j.ok?"DONE (verified, radio restarts in 20 s):\n"+j.lines.join("\n")+"\nbackup "+j.backup:"Cannot change: "+(j.error||"?");};
$("srestart").onclick=async()=>{if(!confirm("Restart the server now? Everyone will have to log in again."))return;
 const j=await post("/api/server/restart",{});if(!j.ok){$("rmsg").textContent="Cannot restart: "+(j.error||"?");return;}
 $("rmsg").textContent="server restarting...";setTimeout(()=>location="/",8000);};
$("rrestart").onclick=async()=>{if(!confirm("Restart the radio now?"))return;const j=await post("/api/radio/restart",{});$("rmsg").textContent=j.ok?"restart sent":"Cannot restart: "+(j.error||"?");};
function renderContacts(list){const d=$("contacts");d.textContent="";const dl=$("cl");dl.textContent="";
 for(const c of list){const o=mk("option");o.value=c.call;dl.appendChild(o);
  const r=mk("div");r.className="row";r.appendChild(mk("span",c.call.padEnd(10)+" "+c.name+(c.notes?"  - "+c.notes:"")+"  "));
  const u=mk("button","Use");u.onclick=()=>{compose_to(c.call);};
  const e=mk("button","Edit");e.onclick=()=>{$("cc").value=c.call;$("cn").value=c.name;$("cnote").value=c.notes;};
  const x=mk("button","Delete");x.onclick=async()=>{const j=await post("/api/contacts/delete",{call:c.call});$("cmsg").textContent=j.ok?"deleted":(j.error||"failed");};
  for(const b of [u,e,x]){r.appendChild(b);r.appendChild(document.createTextNode(" "));}d.appendChild(r);}
 if(!list.length)d.textContent="(no contacts yet)";}
$("csave").onclick=async()=>{const j=await post("/api/contacts/save",{call:$("cc").value,name:$("cn").value,notes:$("cnote").value});
 $("cmsg").textContent=j.ok?"saved":(j.error||"failed");if(j.ok){$("cc").value=$("cn").value=$("cnote").value="";}};
function bar(){
 const b=document.getElementById("bar");b.textContent="";
 const add=(t,c)=>{const s=document.createElement("span");s.textContent=t;if(c)s.className=c;b.appendChild(s)};
 add("SDTMF  "+(st.callsign||"")+"  |  AIOC: ");add(st.aioc?"connected":"NOT CONNECTED",st.aioc?"ok":"bad");
 add("  |  TX: ");add(st.armed?"ARMED (live)":"DISARMED (dry run)",st.armed?"bad":"ok");
 if(st.control==st.me){const a=document.createElement("button");a.textContent=st.armed?"Disarm":"ARM";a.onclick=async()=>{const j=await post("/api/arm",{armed:!st.armed});if(!j.ok)alert(j.error||"failed");};b.appendChild(document.createTextNode(" "));b.appendChild(a);}
 add("  |  radio: ");add(st.radio&&st.radio.up?(st.warnings&&st.warnings.length?"WARNING":"ok"):"NOT ANSWERING",st.radio&&st.radio.up&&!(st.warnings&&st.warnings.length)?"ok":"bad");if(st.radio&&st.radio.up)add(" "+st.radio.mhz.toFixed(3)+" "+st.radio.mod+" sq"+st.radio.squelch+(st.rssi?" rssi "+st.rssi[0]:""));
 add("  |  control: ");
 add(st.control==null?"nobody":(st.control==st.me?"you":"session "+st.control));
 if(st.control!=st.me){const x=document.createElement("button");x.textContent="Take control";x.onclick=()=>fetch("/api/take_control",{method:"POST"});b.appendChild(document.createTextNode("  "));b.appendChild(x);}
 const o=document.createElement("button");o.textContent="Log out";o.onclick=()=>fetch("/logout",{method:"POST"}).then(()=>location="/");
 b.appendChild(document.createTextNode("  "));b.appendChild(o);}
const es=new EventSource("/events");
es.addEventListener("snapshot",e=>{msgs.clear();for(const m of JSON.parse(e.data))msgs.set(m.id,m);render();});
es.addEventListener("msg",e=>{const m=JSON.parse(e.data);msgs.set(m.id,m);render();});
es.addEventListener("contacts",e=>renderContacts(JSON.parse(e.data)));
let slast="[]";
es.addEventListener("status",e=>{st=JSON.parse(e.data);bar();radio();txshow();fileshow();const s=JSON.stringify((st.tx||{}).sent||[]);if(s!==slast){slast=s;render();}});
$("capture").checked=capon;
$("capture").onchange=()=>{capon=$("capture").checked;localStorage.setItem("sdtmf_capture",capon?"1":"0");
 kept=new Set(capon?[]:[...[...msgs.values()].map(rkey),...sentlist().map(skey)]);keep("sdtmf_kept",kept);render();};
let flast=null;
function fileshow(){const f=st.file||{};$("fstate").textContent=f.state||"idle";$("faccept").checked=!!f.receive;
 const key=JSON.stringify([f.receive,f.files]);if(key===flast)return;flast=key;
 const d=$("frecv");d.textContent="Received files:";
 const l=mk("div");l.id="frecvlist";d.appendChild(l);
 for(const n of (f.files||[])){const a=mk("a",n);a.href="/files/"+n;a.style.display="block";l.appendChild(a);}}
$("faccept").onchange=async()=>{const j=await post("/api/file/accept",{on:$("faccept").checked});
 $("amsg").textContent=j.ok?"saved":(j.error||"failed");if(!j.ok)$("faccept").checked=!$("faccept").checked;};
$("fsend").onclick=async()=>{const f=$("ffile").files[0];if(!$("fto").value.trim()){$("fmsg").textContent="enter the callsign to send to";return;}
 if(!f){$("fmsg").textContent="choose a file first";return;}
 if(f.size<1||f.size>4096){$("fmsg").textContent="file must be 1 to 4096 bytes";return;}
 const b=new Uint8Array(await f.arrayBuffer());const j=await post("/api/file/send",{to:$("fto").value,name:f.name,data:btoa(String.fromCharCode(...b))});
 $("fmsg").textContent=j.ok?"started":(j.error||"failed");};
$("fstop").onclick=async()=>{const j=await post("/api/tx/cancel",{});$("fmsg").textContent=j.ok?"stopping":(j.error||"failed");};
function txshow(){
 const t=st.tx||{},q=t.queue||[],r=t.recent||[],j=q.length?q[q.length-1]:r[r.length-1];let line="nothing sent";
 if(j){line="("+j.src+"/"+j.dst+"): "+j.text;
  if(j.state!="sent")line+="  - "+j.state+(j.detail?": "+j.detail:"");else if(!j.live)line+="  - dry run, not transmitted";}
 document.getElementById("txq").textContent=line;}
$("send").onclick=async()=>{const j=await post("/api/send",{dst:$("to").value,text:$("txt").value});
 $("smsg").textContent=j.ok?("queued #"+j.job.id+(j.live?" (LIVE)":" (dry run: the AIOC only simulates it)")):(j.error||"failed");if(j.ok)$("txt").value="";};
$("txcancel").onclick=async()=>{const j=await post("/api/tx/cancel",{});$("smsg").textContent=j.ok?"cancelled":(j.error||"failed");};
function radio(){
 const r=st.radio||{},L=[];
 if(!r.up){L.push("Radio: NOT ANSWERING"+(r.error?" ("+r.error+")":""));}
 else{L.push("Radio: "+r.version+"   TX VFO "+r.tx_vfo+" (channel "+r.channel+")");
  L.push("  "+r.mhz.toFixed(5)+" MHz  "+r.mod+"  "+r.bandwidth+"  power "+r.power);
  L.push("  squelch "+r.squelch+"   mic "+r.mic+"   battery save "+(r.batsav?r.batsav:"off")+"   battery raw "+r.battery_raw+" (no volts scale yet)");}
 L.push("  RSSI: "+(st.rssi?st.rssi[0]+"  noise "+st.rssi[1]+"  glitch "+st.rssi[2]:"no valid reading"));
 L.push("  Audio level from the radio: "+(st.level?"rms "+st.level[0]+" dBFS, peak "+st.level[1]+" dBFS (recommended range: not measured yet)":"no report"));
 for(const w of (st.warnings||[]))L.push("  WARNING: "+w);
 document.getElementById("radio").textContent=L.join("\n");}
es.onerror=()=>{st.aioc=false;document.getElementById("bar").textContent="server connection lost, retrying...";};
</script>"""


class H(BaseHTTPRequestHandler):
    server_version = "sdtmf-web/1"

    def log_message(self, *a):
        pass

    def tok(self):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        t = c["sid"].value if "sid" in c else None
        return t if t in APP.sessions else None

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def redirect(self, where, extra=()):
        self.send(303, "", extra=[("Location", where)] + list(extra))

    def same_origin(self):
        o = self.headers.get("Origin")
        return o is None or urlparse(o).netloc == self.headers.get("Host")

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            return self.send(200, HOME % "")
        t = self.tok()
        if t is None:
            return self.redirect("/")
        if p == "/app":
            return self.send(200, PAGE)
        if p == "/events":
            return self.events(t)
        if p.startswith("/files/") and p[7:] in APP.xfer.files():
            with open(os.path.join(APP.xfer.folder, p[7:]), "rb") as f:
                return self.send(200, f.read(), "application/octet-stream", [("Content-Disposition", 'attachment; filename="%s"' % p[7:])])
        self.send(404, "not found", "text/plain")

    def events(self, t):
        q = queue.Queue()
        q.token = t
        with APP.lock:
            APP.subs.append(q)
            APP.sse[t] = APP.sse.get(t, 0) + 1
            snap = list(APP.st.msgs[-500:])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(("event: snapshot\ndata: %s\n\n" % json.dumps(snap)).encode())
            self.wfile.write(("event: status\ndata: %s\n\n" % json.dumps(APP.status(t))).encode())
            self.wfile.write(("event: contacts\ndata: %s\n\n" % json.dumps(APP.contacts.listing())).encode())
            self.wfile.flush()
            while True:
                try:
                    self.wfile.write(q.get(timeout=15).encode())
                except queue.Empty:
                    self.wfile.write(b": hb\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            with APP.lock:
                if q in APP.subs:
                    APP.subs.remove(q)
            APP.stream_closed(t)

    def do_POST(self):
        p = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(n, 16384)).decode("utf-8", "replace")
        if not self.same_origin():
            return self.send(403, "bad origin", "text/plain")
        if p == "/login":
            return self.login(body)
        t = self.tok()
        if t is None:
            return self.send(401, "login required", "text/plain")
        if p == "/api/take_control":
            APP.take_control(t)
            return self.send(200, "ok", "text/plain")
        if p.startswith("/api/"):
            return self.api(p, t, body)
        if p == "/logout":
            APP.log("login", "logout session %s" % APP.sessions.get(t, {}).get("n"))
            APP.end_session(t)
            return self.send(200, "ok", "text/plain", [("Set-Cookie", "sid=; Max-Age=0; Path=/")])
        self.send(404, "not found", "text/plain")

    def jsend(self, code, obj):
        self.send(code, json.dumps(obj), "application/json")

    def api(self, p, t, body):
        try:
            req = json.loads(body or "{}")
            if not isinstance(req, dict):
                raise ValueError
        except ValueError:
            return self.jsend(400, {"ok": False, "error": "bad request"})
        try:
            if p == "/api/preview":                     # harmless: nothing is sent, any logged-in session may ask
                pl = compose.plan(str(req.get("dst", "")), str(req.get("text", "")), APP.cfg["callsign"], int(APP.cfg["baud"]))
                return self.jsend(200, {"ok": True, "summary": compose.summary(pl), "frames": pl["frame_texts"]})
            if p in ("/api/radio/preview", "/api/radio/apply", "/api/radio/restart"):
                if not APP.has_control(t):
                    return self.jsend(403, {"ok": False, "error": "take control first"})
                if p.endswith("restart"):
                    APP.radio_restart()
                    return self.jsend(200, {"ok": True})
                ch = req.get("changes")
                if not isinstance(ch, dict):
                    return self.jsend(400, {"ok": False, "error": "bad request"})
                if p.endswith("preview"):
                    writes, lines = APP.radio_plan(ch)
                    return self.jsend(200, {"ok": True, "lines": lines, "blocks": len(writes)})
                lines, res = APP.radio_apply(ch)
                return self.jsend(200, {"ok": True, "lines": lines, "backup": os.path.basename(res["backup"])})
            if p == "/api/server/restart":
                if not APP.has_control(t):
                    return self.jsend(403, {"ok": False, "error": "take control first"})
                APP.log("radio", "server RESTART requested from the web page")
                threading.Thread(target=APP.restart_server, daemon=True).start()
                return self.jsend(200, {"ok": True})
            if p == "/api/file/accept":
                if not APP.has_control(t):
                    return self.jsend(403, {"ok": False, "error": "take control first"})
                APP.set_file_receive(bool(req.get("on")))
                return self.jsend(200, {"ok": True})
            if p in ("/api/arm", "/api/send", "/api/tx/cancel", "/api/file/send"):
                if not APP.has_control(t):
                    APP.log("transmit", "REFUSED %s: no control (session %s)" % (p, APP.sessions.get(t, {}).get("n")))
                    return self.jsend(403, {"ok": False, "error": "take control first"})
                if p == "/api/arm":
                    APP.set_armed(bool(req.get("armed")), "web, session %s" % APP.sessions.get(t, {}).get("n"))
                    return self.jsend(200, {"ok": True, "armed": APP.armed})
                if p == "/api/tx/cancel":
                    APP.xfer.cancel.set()
                    APP.tx.cancel()
                    return self.jsend(200, {"ok": True})
                if p == "/api/file/send":
                    APP.xfer.start(str(req.get("to", "")), str(req.get("name", "")), base64.b64decode(str(req.get("data", "")), validate=True))
                    return self.jsend(200, {"ok": True})
                job = APP.tx_submit(str(req.get("dst", "")), str(req.get("text", "")))
                return self.jsend(200, {"ok": True, "job": job, "live": APP.armed})
            if p in ("/api/contacts/save", "/api/contacts/delete"):
                if not APP.has_control(t):
                    return self.jsend(403, {"ok": False, "error": "take control first"})
                if p.endswith("save"):
                    APP.contacts.save(str(req.get("call", "")), str(req.get("name", "")), str(req.get("notes", "")))
                else:
                    APP.contacts.delete(str(req.get("call", "")))
                APP.broadcast("contacts", APP.contacts.listing())
                return self.jsend(200, {"ok": True})
        except ValueError as e:
            if p in ("/api/arm", "/api/send", "/api/tx/cancel"):
                APP.log("transmit", "REFUSED %s: %s" % (p, e))
            return self.jsend(400, {"ok": False, "error": str(e)})
        self.jsend(404, {"ok": False, "error": "no such function"})

    def login(self, body):
        ip = self.client_address[0]
        now = time.time()
        f = APP.fails.setdefault(ip, [0, 0.0])
        if f[1] > now:
            APP.log("login", "REFUSED (locked) from %s" % ip)
            return self.send(429, HOME % "<p><b>Too many wrong passwords. Wait a minute.</b></p>")
        pw = parse_qs(body).get("pw", [""])[0]
        if APP.cfg["password_hash"] and check_hash(pw, APP.cfg["password_hash"]):
            f[0] = 0
            tok = APP.new_session(ip)
            APP.log("login", "OK from %s, session %s" % (ip, APP.sessions[tok]["n"]))
            return self.redirect("/app", [("Set-Cookie", "sid=%s; HttpOnly; SameSite=Strict; Path=/" % tok)])
        f[0] += 1
        if f[0] >= 5:
            f[1] = now + 60
            f[0] = 0
        APP.log("login", "FAILED from %s" % ip)
        time.sleep(1.0)
        self.send(401, HOME % "<p><b>Wrong password.</b></p>")


DEMO = [(1.0, "RX seq=20 type=0 t=1 n=40 fixed=0 lane=2: CQ DE N0AB: Testing the new server, frame one "),
        (1.5, "RX seq=50 type=0 t=1 n=30 fixed=0 lane=1: N0XYZ DE K1ABC: are you there? DE K1ABC"),
        (2.0, "RX seq=21 type=0 t=1 n=40 fixed=1 lane=2: CQ DE N0AB: and frame two "),
        (3.0, "RX seq=23 type=0 t=1 n=40 fixed=0 lane=2: CQ DE N0AB: frame four after a gap DE N0AB"),
        (4.0, "RX seq=7 type=0 t=1 n=30 fixed=0 lane=5: K2XYZ DE N0CALL: this starts but never finishes ")]


def demo_feed(app):
    for dt, line in DEMO:
        time.sleep(dt)
        app.on_line(line)


def main():
    global APP
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(BASE, "config.json"))
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    if a.init:
        if os.path.exists(a.config):
            sys.exit("config exists, not overwriting: " + a.config)
        pw = getpass.getpass("New password: ")
        if pw != getpass.getpass("Again: ") or len(pw) < 8:
            sys.exit("passwords differ or are shorter than 8 characters")
        call = input("Your callsign: ").strip().upper()
        if not compose.valid_dst(call) or call in ("CQ", "ALL"):
            sys.exit("not a callsign")
        cfg = dict(DEFAULTS, password_hash=make_hash(pw), callsign=call)
        with open(a.config, "w") as f:
            json.dump(cfg, f, indent=2)
        os.chmod(a.config, 0o600)
        sys.exit("wrote %s (listens on 127.0.0.1; edit \"listen\" to your LAN address to open it to the LAN)" % a.config)
    with open(a.config) as f:
        cfg = dict(DEFAULTS, **json.load(f))
    if not cfg["password_hash"]:
        sys.exit("no password set: run --init")
    APP = App(cfg)
    APP.cfg_path = a.config
    threading.Thread(target=APP.tick_loop, daemon=True).start()
    if a.demo:
        APP.on_aioc_state(True)
        threading.Thread(target=demo_feed, args=(APP,), daemon=True).start()
    else:
        APP.link = aioc.AiocLink(cfg["aioc_port"], APP.on_line, APP.on_aioc_state)
        APP.link.start()
        threading.Thread(target=APP.radio_loop, daemon=True).start()
    srv = ThreadingHTTPServer((cfg["listen"], int(cfg["port"])), H)
    srv.daemon_threads = True
    print("listening on http://%s:%s/  (%s)" % (cfg["listen"], cfg["port"], "demo" if a.demo else cfg["aioc_port"]), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if APP.link is not None:
            APP.set_armed(False, "server shutting down")
            APP.link.send("L0")             # stop the once-a-second level report we asked for


if __name__ == "__main__":
    main()
