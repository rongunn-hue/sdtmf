import struct, tempfile, os, unittest
import server, k5write


class FakeLink:
    def __init__(self):
        self.s = bytes([0, 3, 0, 0, 0, 0, 0, 2]); self.v = struct.pack("<I", 14649000) + bytes(7) + bytes([0, 2, 0, 0, 0])
        self.applied = None
    def current_blocks(self): return self.s, self.v, 0x0CC0
    def apply(self, writes, restart=True):
        self.applied = (writes, restart); return {"backup": "/x/eeprom_test.bin", "blocks": len(writes), "verified": True, "restarted": restart}


class T(unittest.TestCase):
    def app(self):
        d = tempfile.mkdtemp()
        cfg = dict(server.DEFAULTS); cfg.update(log_dir=d, contacts_file=os.path.join(d, "c.json"))
        a = server.App(cfg); a.rlink = FakeLink(); return a

    def test_plan_and_apply(self):
        a = self.app()
        w, lines = a.radio_plan({"squelch": 4})
        self.assertEqual(lines, ["squelch 3 -> 4"]); self.assertEqual(len(w), 1)
        lines, res = a.radio_apply({"squelch": 4})
        self.assertTrue(a.rlink.applied[1]); self.assertEqual(a.rlink.applied[0][0][0], 0x0E70)

    def test_refusals(self):
        a = self.app()
        for bad in ({"squelch": 3}, {"squelch": 11}, {"mhz": 450}, {"foo": 1}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                a.radio_apply(bad)
        self.assertIsNone(a.rlink.applied)                       # nothing written for a no-op or a bad request
        a.rlink = None
        with self.assertRaises(ValueError):
            a.radio_plan({"squelch": 4})

if __name__ == "__main__":
    unittest.main()
