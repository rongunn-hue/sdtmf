import importlib.util, os, random, string, tempfile, unittest
import compose, contacts

REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aioc", "tools", "sdtmf_addr.py")


class T(unittest.TestCase):
    def test_calls(self):
        for ok in ("N0XYZ", "N0AB", "K1ABC", "N0XYZ-7", "N0XYZ-15", "CQ", "ALL"):
            self.assertTrue(compose.valid_dst(ok), ok)
        for bad in ("", "HELLO", "N0XYZ-16", "0XYZ", "N0XYZDEF", "n0xyz", "N0XYZ-"):
            self.assertFalse(compose.valid_dst(bad), bad)

    def test_clean(self):
        self.assertEqual(compose.clean("a\r\nb\tc  d"), "a  b c  d")
        with self.assertRaises(ValueError): compose.clean("café")

    def test_plan_short(self):
        p = compose.plan("cq", "hello", "N0XYZ")
        self.assertEqual((p["dst"], p["frames"], p["bursts"], p["signed"]), ("CQ", 1, [1], True))
        self.assertEqual(p["frame_texts"], ["CQ DE N0XYZ: hello DE N0XYZ"])

    def test_airtime_matches_firmware_formula(self):
        self.assertEqual(compose.airtime_ms(1, 300), 1 * (292000 // 300 + 100) + compose.LEAD_MS + 350)
        self.assertEqual(compose.frames_per_burst(300), 4)      # 4 frames = 4.8 s
        self.assertEqual(compose.frames_per_burst(150), 4)      # 4 frames = 9.2 s
        self.assertEqual(compose.frames_per_burst(75), 2)       # 3 frames would be 12.5 s

    def test_long_message_is_split_into_bursts(self):
        p = compose.plan("CQ", "x" * 1000, "N0XYZ", 300)
        self.assertEqual(sum(p["bursts"]), p["frames"]); self.assertGreater(len(p["bursts"]), 1)
        self.assertTrue(all(n <= 4 for n in p["bursts"]))
        p75 = compose.plan("CQ", "x" * 300, "N0XYZ", 75)
        self.assertTrue(all(n <= 2 for n in p75["bursts"]))

    def test_errors(self):
        with self.assertRaises(ValueError): compose.plan("HELLO", "x", "N0XYZ")
        with self.assertRaises(ValueError): compose.plan("CQ", "café", "N0XYZ")

    def test_same_as_reference_tool(self):
        if not os.path.exists(REF): self.skipTest("reference tool not present")
        sp = importlib.util.spec_from_file_location("ref", REF); ref = importlib.util.module_from_spec(sp); sp.loader.exec_module(ref)
        rnd = random.Random(7)
        for _ in range(400):
            dst = rnd.choice(["CQ", "ALL", "N0AB", "K1ABC", "N0XYZ-3"])
            body = "".join(rnd.choice(string.printable[:95]) for _ in range(rnd.randint(0, 700)))
            self.assertEqual(compose.frames_for(dst, "N0XYZ", compose.clean(body)), ref.build(dst, body, "N0XYZ"))

    def test_contacts(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json"); c = contacts.Contacts(p)
            c.save("n0ab", "Neighbour", "met at the club"); c.save("K1ABC")
            self.assertEqual([x["call"] for x in contacts.Contacts(p).listing()], ["K1ABC", "N0AB"])
            with self.assertRaises(ValueError): c.save("HELLO")
            with self.assertRaises(ValueError): c.save("K1ABC", "x" * 41)
            c.delete("k1abc"); self.assertEqual([x["call"] for x in contacts.Contacts(p).listing()], ["N0AB"])


if __name__ == "__main__":
    unittest.main()


class TestKeyUpLead(unittest.TestCase):
    def test_valid_t_command(self):
        import aioc
        for ok in ("T100", "T600", "T2000"):
            self.assertTrue(aioc.valid_tx_command(ok), ok)
        for bad in ("T", "T99", "T2001", "T-5", "Tabc", "T6 00"):
            self.assertFalse(aioc.valid_tx_command(bad), bad)

    def test_lead_in_airtime_and_burst_planning(self):
        old = compose.LEAD_MS
        try:
            compose.LEAD_MS = 150
            a = compose.airtime_ms(4, 300)
            compose.LEAD_MS = 2000
            self.assertEqual(compose.airtime_ms(4, 300) - a, 1850)
            self.assertLessEqual(compose.airtime_ms(compose.frames_per_burst(300), 300), compose.PTT_MAX_SECONDS * 1000 - 1000)
        finally:
            compose.LEAD_MS = old


class TestMaxFrames(unittest.TestCase):
    def test_frames_per_burst_follows_the_limit(self):
        old = compose.MAX_FRAMES
        try:
            compose.MAX_FRAMES = 4
            self.assertEqual(compose.frames_per_burst(300), 4)
            compose.MAX_FRAMES = 8
            self.assertEqual(compose.frames_per_burst(300), 8)           # 8 frames fit the 12 s PTT limit at 300 baud with a 600 ms lead
            self.assertLess(compose.frames_per_burst(150), 8)            # slower speeds still split earlier
            self.assertGreaterEqual(compose.frames_per_burst(75), 1)
            steps = compose.send_plan("CQ", "x" * 646, "N0XYZ", 300)
            self.assertEqual(len(steps), 1)                              # 646 chars = 6 frames = ONE transmission with an 8-frame limit
        finally:
            compose.MAX_FRAMES = old


class TestCommandLength(unittest.TestCase):
    def test_longest_8_frame_command_is_allowed(self):
        import aioc
        old = compose.MAX_FRAMES
        try:
            compose.MAX_FRAMES = 8
            steps = compose.send_plan("CQ", "z" * 900, "N0XYZ", 300)
            self.assertEqual(len(steps), 1)
            cmd, dst, body = steps[0]
            self.assertTrue(aioc.valid_tx_command("%s%s %s" % (cmd, dst, body)))
            self.assertLess(len("%s%s %s" % (cmd, dst, body)), 990)
        finally:
            compose.MAX_FRAMES = old
