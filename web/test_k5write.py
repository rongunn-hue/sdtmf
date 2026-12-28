import os, struct, tempfile, unittest
import k5, k5write as w


def decode(frame):
    n = struct.unpack("<H", frame[2:4])[0]
    p = k5.xor_obf(frame[4:4 + n + 2])
    cid, inner = struct.unpack("<HH", p[:4])
    assert k5.crc16(p[:n]) == struct.unpack("<H", p[n:n + 2])[0]
    return cid, p[4:4 + inner]


class T(unittest.TestCase):
    def test_write_frame_decodes(self):
        cid, body = decode(w.build_write(0x0E70, bytes(range(8))))
        self.assertEqual(cid, 0x051D)
        self.assertEqual(struct.unpack("<HBBI", body[:8]), (0x0E70, 8, 0, 1))
        self.assertEqual(body[8:], bytes(range(8)))

    def test_refusals(self):
        for off, d in ((0x1E00, bytes(8)), (0x1DF8 + 8, bytes(8)), (0x1FF8, bytes(8)), (0x0E71, bytes(8)),
                       (0x0E70, bytes(7)), (0x0E70, b""), (0x0E70, bytes(72)), (-8, bytes(8)), (0x1DF8, bytes(16))):
            with self.assertRaises(ValueError, msg=hex(off)):
                w.build_write(off, d)
        w.build_write(0x1DF8, bytes(8))          # last block below the protected area is allowed

    def test_reset_frame(self):
        self.assertEqual(decode(w.build_reset()), (0x05DD, b""))

    def test_check_change(self):
        self.assertEqual(w.check_change({"squelch": 3, "mic": 2, "mhz": 146.49, "bandwidth": "narrow", "power": "low"})["mhz"], 146.49)
        for bad in ({"squelch": 10}, {"squelch": -1}, {"squelch": True}, {"squelch": "3"}, {"mic": 5}, {"mhz": 100}, {"mhz": "x"},
                    {"mhz": 146.4901}, {"bandwidth": "huge"}, {"power": "max"}, {"volume": 3}, {"eeprom": 1}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                w.check_change(bad)

    def blocks(self):
        s = bytearray(8); s[1], s[7] = 3, 2
        v = bytearray(16); v[0:4] = struct.pack("<I", 14649000); v[11] = 0x00; v[12] = 0b00000010   # narrow, low
        return bytes(s), bytes(v)

    def test_plan_only_changed_blocks(self):
        s, v = self.blocks()
        wr, lines = w.plan(s, v, 0x0CC0, {"squelch": 4})
        self.assertEqual([o for o, _ in wr], [0x0E70]); self.assertEqual(wr[0][1][1], 4); self.assertEqual(lines, ["squelch 3 -> 4"])
        wr, _ = w.plan(s, v, 0x0CC0, {"squelch": 3, "mic": 2})
        self.assertEqual(wr, [])                                             # no change -> no write
        wr, lines = w.plan(s, v, 0x0CC0, {"mhz": 146.52, "bandwidth": "wide", "power": "mid"})
        self.assertEqual(sorted(o for o, _ in wr), [0x0CC0, 0x0CC8])
        new = dict(wr); self.assertEqual(struct.unpack("<I", new[0x0CC0][:4])[0], 14652000)
        self.assertEqual(new[0x0CC8][4], 0b00000100)                         # wide (bit1 clear), mid (bits 3:2 = 1)
        self.assertEqual(len(lines), 3)

    def test_plan_keeps_other_bits(self):
        s, v = self.blocks(); v = bytearray(v); v[12] = 0b11110010; v[11] = 0x30
        wr, _ = w.plan(s, bytes(v), 0x0CC0, {"power": "high"})
        self.assertEqual(dict(wr)[0x0CC8][4], 0b11111010)
        wr, _ = w.plan(s, bytes(v), 0x0CC0, {"mhz": 146.52})
        self.assertEqual(wr[0][1][3], 0)                                     # untouched bytes stay

    def test_apply_refuses_before_touching(self):
        class Fake(w.K5Writer):
            calls = []
            def backup(self): self.calls.append("backup"); return "x"
        f = Fake("/dev/null")
        with self.assertRaises(ValueError):
            f.apply([(0x1E00, bytes(8))])
        with self.assertRaises(ValueError):
            f.apply([])
        self.assertEqual(Fake.calls, [])

    def test_apply_order_with_fake_radio(self):
        class Fake(w.K5Writer):
            def __init__(s):
                s.log, s.mem = [], bytearray(0x2000)
            def backup(s): s.log.append("backup"); return "bk"
            def hello(s): s.log.append("hello"); return "v"
            def _write_txn(s, off, d): s.log.append("write %04X" % off); s.mem[off:off + len(d)] = d
            def eeprom(s, off, n): s.log.append("read %04X" % off); return bytes(s.mem[off:off + n])
            def _send(s, fr): s.log.append("reset")
        f = Fake(); r = f.apply([(0x0E70, bytes([1] * 8))])
        self.assertEqual(f.log, ["backup", "hello", "write 0E70", "read 0E70", "reset"]); self.assertTrue(r["verified"])
        class Bad(Fake):
            def _write_txn(s, off, d): s.log.append("write")
        b = Bad()
        with self.assertRaises(RuntimeError):
            b.apply([(0x0E70, bytes([1] * 8))])
        self.assertNotIn("reset", b.log)                                     # never restart after a failed verify

    def test_k5_module_still_read_only(self):
        for bad in (0x051D, 0x05DD):
            with self.assertRaises(ValueError):
                k5.build_request(bad, b"")


if __name__ == "__main__":
    unittest.main()
