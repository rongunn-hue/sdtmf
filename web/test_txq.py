import threading, time, unittest
import compose, aioc, txq


class Fake:
    """Pretend AIOC: records commands, answers like the firmware does."""
    def __init__(self, replies=None):
        self.cmds, self.replies, self.q = [], replies or {}, None
    def send(self, cmd):
        self.cmds.append(cmd)
        dst, _, body = cmd[1:].partition(" ")
        n = len(compose.frames_for(dst, "N0XYZ", body, sign_last=(cmd[0] == "M")))        # answer with the frame count the real firmware would report
        r = self.replies.get(cmd[0], ["TX start (DRY RUN, PTT not asserted): %d frame(s)" % n, "TX frame %d/%d sent" % (n, n), "TX done, 1234 ms, DAC underruns 0"])
        def go():
            time.sleep(0.02)
            for line in r:
                self.q.on_line(line)
        threading.Thread(target=go, daemon=True).start()
        return True


def make(fake, armed=False, **kw):
    notes = []
    q = txq.TxQueue(fake.send, lambda: armed, lambda k, l: notes.append((k, l)), lambda: None, gap_s=0.01, timeout_scale=0.01, **kw)
    fake.q = q
    return q, notes


def wait(q, t=5):
    end = time.time() + t
    while not q.idle() and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.05)


class T(unittest.TestCase):
    def test_short_message_is_one_M(self):
        f = Fake(); q, _ = make(f)
        q.submit("N0AB", "hello", "N0XYZ"); wait(q)
        self.assertEqual(f.cmds, ["MN0AB hello"])
        self.assertEqual(q.snapshot()["recent"][-1]["state"], "sent")

    def test_long_message_is_N_then_M(self):
        f = Fake(); q, _ = make(f)
        q.submit("N0AB", "x" * 700, "N0XYZ"); wait(q)
        self.assertEqual([c[0] for c in f.cmds], ["N", "M"])
        self.assertEqual(len(f.cmds[0]) - len("NN0AB "), 452)
        self.assertEqual(q.snapshot()["recent"][-1]["done"], 2)

    def test_error_fails_job_and_drops_queue(self):
        f = Fake({"M": ["listen before talk: threshold 220", "ERR channel busy, or the radio gave no valid RSSI, not transmitting"]}); q, notes = make(f)
        q.submit("N0AB", "one", "N0XYZ"); q.submit("N0AB", "two", "N0XYZ"); wait(q)
        self.assertEqual(f.cmds, ["MN0AB one"])                       # the second job was never sent
        rec = q.snapshot()["recent"]
        self.assertEqual([r["state"] for r in rec], ["failed", "cancelled"])
        self.assertIn("channel busy", rec[0]["detail"])

    def test_silence_aborts_with_X(self):
        f = Fake({"M": []}); q, _ = make(f)
        q.submit("N0AB", "hello", "N0XYZ"); wait(q, 8)
        self.assertEqual(f.cmds, ["MN0AB hello", "X"])
        self.assertEqual(q.snapshot()["recent"][-1]["state"], "failed")

    def test_cancel(self):
        f = Fake({"M": []}); q, _ = make(f)
        q.submit("N0AB", "a", "N0XYZ"); q.submit("N0AB", "b", "N0XYZ"); time.sleep(0.05); q.cancel(); wait(q, 8)
        self.assertIn("X", f.cmds); self.assertNotIn("MN0AB b", f.cmds)

    def test_bad_destination_refused_before_queueing(self):
        f = Fake(); q, _ = make(f)
        with self.assertRaises(ValueError):
            q.submit("bad!", "hello", "N0XYZ")
        self.assertEqual(f.cmds, []); self.assertTrue(q.idle())

    def test_live_flag_follows_arm_state(self):
        f = Fake(); q, notes = make(f, armed=True)
        q.submit("N0AB", "hello", "N0XYZ"); wait(q)
        self.assertTrue(any("LIVE" in l for k, l in notes))

    def test_every_command_it_sends_is_allowed_by_the_aioc_module(self):
        f = Fake(); q, _ = make(f)
        q.submit("CQ", "y" * 600, "N0XYZ"); wait(q)
        self.assertTrue(f.cmds and all(aioc.valid_tx_command(c) for c in f.cmds))


if __name__ == "__main__":
    unittest.main()


class TestCutShort(unittest.TestCase):
    def test_frame_count_mismatch_aborts_with_X(self):
        # the AIOC reports 5 frames for a message that needs 6 (what fw 0.9 did with a 636-character message): stop at once
        f = Fake({"M": ["TX start: 5 frame(s) to CQ from N0XYZ at 300 baud", "TX frame 1/5 sent"]}); q, _ = make(f)
        q.submit("CQ", "y" * 400, "N0XYZ"); wait(q, 8)                  # 400 chars = 4 frames; the fake claims 5
        self.assertEqual(f.cmds[-1], "X")
        rec = q.snapshot()["recent"][-1]
        self.assertEqual(rec["state"], "failed")
        self.assertIn("cut short", rec["detail"])

    def test_matching_count_is_fine(self):
        f = Fake(); q, _ = make(f)
        q.submit("CQ", "y" * 400, "N0XYZ"); wait(q)
        self.assertEqual(q.snapshot()["recent"][-1]["state"], "sent")
