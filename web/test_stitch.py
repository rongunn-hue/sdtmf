import unittest
from stitch import Stitcher, parse_rx, parse_text


class T(unittest.TestCase):
    def S(self):
        return Stitcher("N0XYZ", 60.0)

    def test_parse_rx(self):
        r = parse_rx("RX seq=7 type=0 t=1 n=20 fixed=1 lane=3: N0XYZ DE N0AB: hi\r\n")
        self.assertEqual((r["seq"], r["type"], r["fixed"], r["text"]), (7, 0, 1, "N0XYZ DE N0AB: hi"))
        self.assertIsNone(parse_rx("TX start: 1 frame(s)"))
        self.assertIsNone(parse_rx("LVL dc=1 rms=2 peak=3 (of 32768)"))

    def test_parse_text(self):
        self.assertEqual(parse_text("CQ DE N0XYZ: hello there"), ("CQ", "N0XYZ", "hello there"))
        self.assertEqual(parse_text("A1B DE N0XYZ-7:  two spaces"), ("A1B", "N0XYZ-7", " two spaces"))
        self.assertIsNone(parse_text("just some text"))

    def test_three_frames_complete(self):
        s = self.S()
        m = s.feed(10, "CQ DE N0AB: first part ", 100.0); self.assertEqual(m["state"], "receiving")
        s.feed(11, "CQ DE N0AB: second part ", 101.0)
        m = s.feed(12, "CQ DE N0AB: the end DE N0AB", 102.0)
        self.assertEqual(m["state"], "complete"); self.assertEqual(m["text"], "first part second part the end")
        self.assertEqual(m["frames"], 3); self.assertTrue(m["to_me"]); self.assertEqual(s.open, {})

    def test_gap_marker(self):
        s = self.S()
        s.feed(5, "N0XYZ DE N0AB: one ", 1.0)
        m = s.feed(7, "N0XYZ DE N0AB: three DE N0AB", 2.0)
        self.assertEqual(m["text"], "one [1 frame(s) missing] three"); self.assertEqual(m["gaps"], 1)

    def test_seq_wraps_modulo_256(self):
        s = self.S()
        s.feed(255, "CQ DE N0AB: a ", 1.0)
        m = s.feed(0, "CQ DE N0AB: b", 2.0)
        self.assertEqual(m["text"], "a b"); self.assertEqual(m["gaps"], 0)

    def test_duplicate_ignored(self):
        s = self.S()
        s.feed(3, "CQ DE N0AB: x", 1.0)
        self.assertIsNone(s.feed(3, "CQ DE N0AB: x", 2.0))
        self.assertEqual(s.msgs[0]["text"], "x")

    def test_big_jump_starts_new_message(self):
        s = self.S()
        a = s.feed(5, "CQ DE N0AB: old ", 1.0)
        b = s.feed(100, "CQ DE N0AB: new", 2.0)
        self.assertIsNot(a, b); self.assertEqual(a["state"], "incomplete"); self.assertEqual(b["text"], "new")

    def test_interleaved_senders(self):
        s = self.S()
        s.feed(1, "CQ DE AAA1A: a1 ", 1.0); s.feed(40, "CQ DE BBB2B: b1 ", 2.0)
        s.feed(2, "CQ DE AAA1A: a2 DE AAA1A", 3.0); s.feed(41, "CQ DE BBB2B: b2 DE BBB2B", 4.0)
        self.assertEqual([m["text"] for m in s.msgs], ["a1 a2", "b1 b2"])
        self.assertTrue(all(m["state"] == "complete" for m in s.msgs))

    def test_quiet_timeout(self):
        s = self.S()
        s.feed(1, "CQ DE N0AB: start ", 0.0)
        self.assertEqual(s.tick(59.0), [])
        ch = s.tick(60.0)
        self.assertEqual(len(ch), 1); self.assertEqual(ch[0]["state"], "incomplete"); self.assertEqual(s.open, {})

    def test_new_message_after_complete(self):
        s = self.S()
        s.feed(1, "CQ DE N0AB: one DE N0AB", 1.0); s.feed(2, "CQ DE N0AB: two DE N0AB", 2.0)
        self.assertEqual([m["text"] for m in s.msgs], ["one", "two"])

    def test_not_convention(self):
        s = self.S()
        m = s.feed(9, "hello without a header", 1.0)
        self.assertEqual((m["src"], m["dst"], m["state"]), ("?", "?", "complete")); self.assertFalse(m["to_me"])

    def test_addressed_to_me(self):
        s = self.S()
        self.assertTrue(s.feed(1, "N0XYZ DE N0AB: hi DE N0AB", 1.0)["to_me"])
        self.assertTrue(s.feed(2, "ALL DE N0AB: hi DE N0AB", 2.0)["to_me"])
        self.assertFalse(s.feed(3, "K1ABC DE N0AB: hi DE N0AB", 3.0)["to_me"])
        self.assertTrue(s.feed(4, "N0XYZ-7 DE N0AB: hi DE N0AB", 4.0)["to_me"])      # SSID ignored

    def test_destination_change(self):
        s = self.S()
        a = s.feed(1, "K1ABC DE N0AB: for abc ", 1.0)
        b = s.feed(2, "K2XYZ DE N0AB: for xyz", 2.0)
        self.assertEqual(a["state"], "incomplete"); self.assertEqual(b["dst"], "K2XYZ")


if __name__ == "__main__":
    unittest.main()
