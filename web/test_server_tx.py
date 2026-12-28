import os, tempfile, threading, time, unittest
import server


class FakeAioc:
    """Pretend TX-build AIOC. confirm=False imitates the RX-only build (refuses D0)."""
    def __init__(self, confirm=True):
        self.app, self.cmds, self.confirm = None, [], confirm
    def send(self, cmd): return True
    def send_tx(self, cmd):
        import aioc
        if not aioc.valid_tx_command(cmd):
            raise ValueError("refused")
        self.cmds.append(cmd)
        def go():
            time.sleep(0.02)
            if cmd == "D0":
                self.app.on_line("dry run OFF: the next M really transmits" if self.confirm else "ERR transmit is not in this build")
            elif cmd == "D1":
                self.app.on_line("dry run ON (PTT never asserted)")
            elif cmd[0] in "MN":
                for l in ("TX start (DRY RUN, PTT not asserted): 1 frame(s)", "TX frame 1/1 sent", "TX done, 1000 ms, DAC underruns 0"):
                    self.app.on_line(l)
        threading.Thread(target=go, daemon=True).start()
        return True


def make(confirm=True):
    d = tempfile.mkdtemp()
    cfg = dict(server.DEFAULTS); cfg.update(log_dir=d, contacts_file=os.path.join(d, "c.json"))
    a = server.App(cfg); f = FakeAioc(confirm); f.app = a; a.link = f; a.aioc_up = True
    a.tx.gap, a.tx.scale = 0.01, 0.01
    return a, f


def settle(a, t=5):
    end = time.time() + t
    while not a.tx.idle() and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.05)


class T(unittest.TestCase):
    def test_starts_disarmed_and_arm_needs_confirmation(self):
        a, f = make()
        self.assertFalse(a.armed)
        a.set_armed(True); self.assertTrue(a.armed); self.assertIn("D0", f.cmds)
        a.set_armed(False); self.assertFalse(a.armed); self.assertEqual(f.cmds[-1], "D1")

    def test_unconfirmed_arm_fails_safe(self):
        a, f = make(confirm=False)
        with self.assertRaises(ValueError):
            a.set_armed(True)
        self.assertFalse(a.armed); self.assertEqual(f.cmds[-1], "D1")

    def test_arm_refused_when_aioc_down(self):
        a, f = make(); a.aioc_up = False
        with self.assertRaises(ValueError):
            a.set_armed(True)
        self.assertEqual(f.cmds, [])

    def test_auto_disarm_triggers(self):
        a, f = make(); t1 = a.new_session("1.1.1.1"); a.take_control(t1); a.set_armed(True); a.end_session(t1); self.assertFalse(a.armed)
        a, f = make(); t1 = a.new_session("1.1.1.1"); t2 = a.new_session("2.2.2.2"); a.take_control(t1); a.set_armed(True); a.take_control(t2); self.assertFalse(a.armed)
        a, f = make(); t1 = a.new_session("1.1.1.1"); a.sse[t1] = 1; a.take_control(t1); a.set_armed(True); a.stream_closed(t1); self.assertFalse(a.armed)
        a, f = make(); a.set_armed(True); a.on_aioc_state(False); self.assertFalse(a.armed)
        a, f = make(); a.set_armed(True); a.check_arm_timeout(time.time() + 601); self.assertFalse(a.armed)
        a, f = make(); a.set_armed(True); a.check_arm_timeout(time.time() + 100); self.assertTrue(a.armed)

    def test_send_while_disarmed_is_a_dry_run(self):
        a, f = make()
        a.tx_submit("N0AB", "hello"); settle(a)
        self.assertEqual(f.cmds, ["MN0AB hello"]); self.assertFalse(a.armed)
        s = a.status(); self.assertEqual(s["tx"]["recent"][-1]["state"], "sent"); self.assertFalse(s["tx"]["recent"][-1]["live"])
        self.assertFalse(s["armed"])

    def test_send_refused_without_aioc(self):
        a, f = make(); a.aioc_up = False
        with self.assertRaises(ValueError):
            a.tx_submit("N0AB", "hello")

    def test_bad_destination(self):
        a, f = make()
        with self.assertRaises(ValueError):
            a.tx_submit("no way", "hello")
        self.assertEqual(f.cmds, [])

    def test_disarm_cancels_queue(self):
        a, f = make(); a.set_armed(True)
        f.send_tx = lambda cmd: (f.cmds.append(cmd) or True)            # never answers: the burst stays in flight
        a.tx_submit("N0AB", "hello"); time.sleep(0.1); a.set_armed(False)
        settle(a, 8)
        self.assertIn("X", f.cmds); self.assertIn("D1", f.cmds)


if __name__ == "__main__":
    unittest.main()


class TestTxWait(unittest.TestCase):
    def test_wait_rules(self):
        import server
        # a config command 1 s ago -> wait the rest of the 6.5 s window
        self.assertAlmostEqual(server.tx_wait_s(100.0, 99.0, 0.0), 5.5)
        # an RSSI request 0.2 s ago -> wait 0.5 s
        self.assertAlmostEqual(server.tx_wait_s(100.0, 0.0, 99.8), 0.5)
        # both quiet -> no wait; the larger of two waits wins
        self.assertEqual(server.tx_wait_s(100.0, 80.0, 90.0), 0.0)
        self.assertAlmostEqual(server.tx_wait_s(100.0, 97.0, 99.9), 3.5)

    def test_config_commands_stamp_the_link(self):
        import k5
        self.assertEqual(set(k5.K5Link.CFG_WINDOW_IDS), {0x0514, 0x051B, 0x051D, 0x052F})
