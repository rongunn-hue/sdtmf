import os, struct, unittest, importlib.util
import k5, aioc


class T(unittest.TestCase):
    def test_only_read_requests(self):
        for bad in (0x051D, 0x0850, 0x0860, 0x0801, 0x05DD, 0x0861, 0x0803):
            with self.assertRaises(ValueError):
                k5.build_request(bad, b"")
        for ok in (0x0514, 0x051B, 0x0529):
            k5.build_request(ok, b"")

    def test_matches_known_good_k5remote(self):
        p = os.path.expanduser("~/aioc/k5remote.py")
        if not os.path.exists(p):
            self.skipTest("k5remote.py not present")
        sp = importlib.util.spec_from_file_location("k5remote", p); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
        body = struct.pack("<HBBI", 0x0E70, 24, 0, 1)
        self.assertEqual(k5.build_request(0x051B, body), m.build_frame(0x051B, body))
        self.assertEqual(k5.build_request(0x0529), m.build_frame(0x0529, b""))
        self.assertEqual(k5.crc16(b"123456789"), 0x31C3)

    def reply(self, cid, body):
        p = struct.pack("<HH", cid, len(body)) + body
        return b"\xAB\xCD" + struct.pack("<H", len(p)) + k5.xor_obf(p) + b"\xde\xca" + b"\xDC\xBA"

    def test_split_replies(self):
        a, b = self.reply(0x052A, struct.pack("<HH", 2037, 1)), self.reply(0x0528, b"\x01\x02\x03\x04")
        got, left = k5.split_replies(b"junk" + a + b + a[:5])
        self.assertEqual([g[0] for g in got], [0x052A, 0x0528])
        self.assertEqual(struct.unpack("<HH", got[0][1]), (2037, 1)); self.assertEqual(left, a[:5])

    def test_decode_slot(self):
        s = bytearray(16); s[0:4] = struct.pack("<I", 14649000); s[11] = 0x00; s[12] = 0b0000_0010
        d = k5.decode_slot(s)
        self.assertEqual((round(d["mhz"], 3), d["mod"], d["bandwidth"], d["power"]), (146.49, "FM", "narrow", "low"))
        s[12] = 0b0000_1000
        d = k5.decode_slot(s); self.assertEqual((d["bandwidth"], d["power"]), ("wide", "high"))

    def test_slot_address(self):
        self.assertEqual(k5.slot_address(202, 0), 0x0CC0)      # VFO A, band 2: verified on the real radio
        self.assertEqual(k5.slot_address(202, 1), 0x0CD0)
        self.assertEqual(k5.slot_address(5, 0), 0x0050)

    def test_aioc_allowlist(self):
        L = aioc.AiocLink("/nonexistent", lambda l: None, lambda s: None)
        for bad in ("M CQ hello", "D0", "K N0XYZ", "Q0", "H1", "V100", "X", "r", "R ", "", "R\nD0", "I"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                L.send(bad)
        for ok in ("R", "L0", "L1"):
            self.assertFalse(L.send(ok))          # allowed, but not connected: returns False, writes nothing


if __name__ == "__main__":
    unittest.main()
