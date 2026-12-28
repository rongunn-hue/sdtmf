"""Transmit queue for the SDTMF web server. Standard library only.

One worker thread sends one job at a time. A job is one message; compose.send_plan() turns it into bursts (N ... N M). Each burst is ONE
AIOC command; the AIOC does listen-before-talk, keys the radio (or only simulates it while it is in dry-run, i.e. the server is DISARMED),
sends the frames and prints "TX done". We follow its lines:
    success:  "TX done"
    failure:  a line starting "ERR " or "TX aborted" -> the job FAILS, the rest of the job and everything queued behind it is dropped
              (nothing is ever resent automatically), the operator decides.
If the AIOC says nothing for the whole allowed time the burst is aborted ("X") and the job fails.
This module never decides to arm: arming is the server's job; here we only read armed() to label the job (LIVE / DRY RUN).
"""
import collections, re, threading, time

import compose

LBT_MAX_S = 15.0           # the firmware gives up listening after 15 s
MARGIN_S = 10.0


class TxQueue:
    def __init__(self, send_cmd, armed, log, notify, baud=300, timeout_scale=1.0, gap_s=0.5):
        self.send_cmd, self.armed, self.log, self.notify = send_cmd, armed, log, notify
        self.baud, self.scale, self.gap = baud, timeout_scale, gap_s
        self.cv = threading.Condition()
        self.jobs = collections.deque()
        self.current = None
        self.history = collections.deque(maxlen=20)
        self.sent = collections.deque(maxlen=200)     # messages that really went out, for the All traffic window
        self._next_id = 1
        self._expect = 0               # frames the burst in flight must have (the AIOC reports its own count in "TX start")
        self._result = None            # set by on_line while a burst is in flight: ("done", text) or ("error", text)
        self._cancel = False
        self._thread = None

    # ---- called by the server
    def submit(self, dst, text, src):
        steps = compose.send_plan(dst, text, src, self.baud)            # raises ValueError for a bad destination / text
        with self.cv:
            job = {"id": self._next_id, "dst": dst.strip().upper(), "src": src.upper(), "chars": len(compose.clean(text)), "text": compose.clean(text),
                   "bursts": len(steps), "steps": steps, "t0": time.time(), "state": "queued", "done": 0, "live": None, "detail": ""}
            self._next_id += 1
            self.jobs.append(job)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            self.cv.notify_all()
        self.log("transmit", "QUEUED job %d to %s: %d chars in %d burst(s)" % (job["id"], job["dst"], job["chars"], job["bursts"]))
        self.notify()
        return self._public(job)

    def cancel(self):
        """Operator abort: drop everything queued and stop the burst in flight."""
        with self.cv:
            self._cancel = True
            dropped = len(self.jobs)
            for j in self.jobs:
                j["state"] = "cancelled"
                self.history.append(self._public(j))
            self.jobs.clear()
            busy = self.current is not None
            self.cv.notify_all()
        try:
            self.send_cmd("X")
        except Exception:
            pass
        self.log("transmit", "CANCEL requested: %d queued job(s) dropped%s" % (dropped, ", burst in flight aborted (X)" if busy else ""))
        self.notify()

    def on_line(self, line):
        """Every AIOC line passes through here."""
        abort = False
        with self.cv:
            if self.current is None or self._result is not None:
                return
            if line.startswith("TX done"):
                self._result = ("done", line)
            elif line.startswith("ERR ") or line.startswith("TX aborted"):
                self._result = ("error", line)
            elif line.startswith("TX start") and self._expect:
                m = re.search(r": (\d+) frame", line)
                if m and int(m.group(1)) != self._expect:      # the AIOC cut the message short (or mis-parsed it): stop at once
                    self._result = ("error", "AIOC would send %s frame(s), expected %d: message cut short, aborted" % (m.group(1), self._expect))
                    abort = True
                else:
                    return
            else:
                return
            self.cv.notify_all()
        if abort:
            try:
                self.send_cmd("X")
            except Exception:
                pass

    def snapshot(self):
        with self.cv:
            cur = [self._public(self.current)] if self.current else []
            return {"queue": cur + [self._public(j) for j in self.jobs], "recent": list(self.history)[-5:], "sent": list(self.sent)}

    def idle(self):
        with self.cv:
            return self.current is None and not self.jobs

    # ---- worker
    @staticmethod
    def _public(j):
        return {k: j[k] for k in ("id", "dst", "src", "text", "chars", "bursts", "state", "done", "live", "detail")}

    def _burst_timeout(self, body_chars):
        room = compose.MAX_CHARS - len(compose.prefix("CQ", "N0XYZ"))
        nfr = max(1, -(-body_chars // max(room, 1)))
        return (LBT_MAX_S + compose.airtime_ms(nfr, self.baud) / 1000.0 + MARGIN_S) * self.scale

    def _run(self):
        while True:
            with self.cv:
                if not self.jobs:
                    self.current = None
                    self.cv.notify_all()
                    return
                job = self.jobs.popleft()
                self.current = job
                self._cancel = False
                job["state"] = "sending"
            self.notify()
            ok, why = True, ""
            for k, (cmd, dst, body) in enumerate(job["steps"]):
                with self.cv:
                    if self._cancel:
                        ok, why = False, "cancelled"
                        break
                    self._result = None
                    self._expect = len(compose.frames_for(dst, job["src"], body, sign_last=(cmd == "M")))
                    job["live"] = bool(self.armed())
                line = "%s%s %s" % (cmd, dst, body)
                self.log("transmit", "job %d burst %d/%d: %s (%s)" % (job["id"], k + 1, len(job["steps"]), cmd, "LIVE" if job["live"] else "DRY RUN"))
                try:
                    sent = self.send_cmd(line)
                except ValueError as e:
                    ok, why = False, "refused: %s" % e
                    break
                if not sent:
                    ok, why = False, "AIOC not connected"
                    break
                end = time.time() + self._burst_timeout(len(body))
                with self.cv:
                    while self._result is None and not self._cancel and time.time() < end:
                        self.cv.wait(0.2)
                    res, canc = self._result, self._cancel
                if canc:
                    ok, why = False, "cancelled"
                    break
                if res is None:
                    try:
                        self.send_cmd("X")
                    except Exception:
                        pass
                    ok, why = False, "no answer from the AIOC (aborted)"
                    break
                if res[0] == "error":
                    ok, why = False, res[1]
                    break
                job["done"] = k + 1
                self.notify()
                if k + 1 < len(job["steps"]):
                    time.sleep(self.gap)
            with self.cv:
                job["state"] = "sent" if ok else ("cancelled" if why == "cancelled" else "failed")
                job["detail"] = why
                self.history.append(self._public(job))
                if ok and job["live"]:
                    self.sent.append({"t0": job["t0"], "dst": job["dst"], "text": job["text"]})
                dropped = 0
                if not ok and why != "cancelled":                      # a failure drops everything queued behind it
                    for j in self.jobs:
                        j["state"] = "cancelled"
                        j["detail"] = "dropped: an earlier job failed"
                        self.history.append(self._public(j))
                        dropped += 1
                    self.jobs.clear()
                self.current = None
            self.log("transmit", "job %d %s%s%s" % (job["id"], job["state"].upper(), (": " + why) if why else "", ("; %d queued job(s) dropped" % dropped) if dropped else ""))
            self.notify()
