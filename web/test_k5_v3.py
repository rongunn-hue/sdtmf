import struct, unittest
import k5, k5write


class FakeLink(k5write.K5Writer):
    """K5Writer with the radio replaced by a dict of RADIO addresses -> bytes (no serial port)."""
    def __init__(self, mem, profile):
        super().__init__("/dev/null", profile)
        self.mem, self.sent = mem, []
    def _eeprom_raw(self, off, n):
        return bytes(self.mem.get(off + i, 0xFF) for i in range(n))
    def _write_frame(self, off, data, radio_off):
        self.sent.append((off, bytes(data), radio_off))


class V3(unittest.TestCase):
    def test_pieces(self):
        self.assertEqual(k5.v3_pieces(0x0E70, 24), [(0xA000, 16), (0xA010, 8)])
        self.assertEqual(k5.v3_pieces(0x0EA8, 8), [(0xA0C0, 8)])
        self.assertEqual(k5.v3_pieces(0x0C80 + 16, 16), [(0x9010, 16)])
        self.assertEqual(k5.v3_pieces(5 * 16, 16), [(80, 16)])

    def test_unmapped_is_refused(self):
        for off in (0x0F00, 0x1E00, 0x1FF8, 0x0EE0):
            with self.assertRaises(ValueError):
                k5.v3_pieces(off, 8)

    def test_slot_address_profiles(self):
        self.assertEqual(k5.slot_address(200, 1), 0x0C90)                 # V1 unchanged
        self.assertEqual(k5.slot_address(1024, 0, "v3"), 0x0C80)
        self.assertEqual(k5.slot_address(1024, 1, "v3"), 0x0C90)
        self.assertEqual(k5.slot_address(1025, 0, "v3"), 0x0CA0)
        self.assertEqual(k5.slot_address(7, 0, "v3"), 7 * 16)

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            k5.K5Link("/dev/null", "v9")

    def test_screen_channels_and_status_v3(self):
        mem = {}
        def put(a, b):
            for i, x in enumerate(b): mem[a + i] = x
        put(0xA000, bytes([0, 5, 0, 0, 0, 0, 0, 3]) + bytes([0, 0, 0, 2, 0, 0, 0, 0]))       # squelch 5, mic 3, battery save 2
        put(0xA010, struct.pack("<8H", 1024, 3, 1024, 1025, 4, 1025, 0, 0))                  # screen A=1024 (VFO band 0), B=1025
        put(0xA0C0, bytes([0, 0, 0, 1, 0, 0, 0, 0]))                                         # TX VFO = B
        slot = bytearray(16); slot[0:4] = struct.pack("<I", 14649000); slot[12] = 0b10
        put(0x9000 + 32, bytes(slot))                                                        # band 1, VFO A (index (1025-1024)*2)
        put(0x9000 + 32 + 16, bytes(slot))                                                   # band 1, VFO B
        L = FakeLink(mem, "v3")
        self.assertEqual(L.screen_channels(), (1024, 1025))
        s, v, off = L.current_blocks()
        self.assertEqual((s[1], s[7], off), (5, 3, 0x0C80 + 32 + 16))                        # TX VFO B on band 1: logical address
        self.assertEqual(k5.decode_slot(v)["mhz"], 146.49)

    def test_write_goes_to_radio_addresses_and_never_to_calibration(self):
        L = FakeLink({}, "v3")
        L._write_txn(0x0E70, bytes(range(8)))
        L._write_txn(0x0C80 + 16, bytes(range(8, 16)))
        self.assertEqual([(w[0], w[2]) for w in L.sent], [(0x0E70, 0xA000), (0x0C90, 0x9010)])
        for bad in (0x1E00, 0x0F00):
            with self.assertRaises(ValueError):
                L._write_txn(bad, bytes(8))
        self.assertEqual(len(L.sent), 2)

    def test_build_write_carries_radio_address(self):
        f = k5write.build_write(0x0E70, bytes(8), 0xA000)
        g = k5write.build_write(0x0E70, bytes(8))
        self.assertNotEqual(f, g)
        with self.assertRaises(ValueError):
            k5write.build_write(0x1E00, bytes(8), 0xB000)                                    # calibration stays protected

    def test_blank_settings_do_not_crash(self):
        L = FakeLink({}, "v3")                       # nothing saved on the radio: every byte 0xFF
        self.assertEqual(L.screen_channels(), (1029, 1029))
        s, v, off = L.current_blocks()
        self.assertEqual(off, 0x0C80 + 16 * ((1029 - 1024) * 2 + 0))
        L2 = FakeLink({0xA010: 300 & 255, 0xA011: 300 >> 8}, "v3")
        with self.assertRaises(ValueError):
            L2.slot_addr(L2.screen_channels()[0], 0)

    def test_profile_guard_and_caps(self):
        L = k5.K5Link("/dev/null", "v3")
        L.txn = lambda cid, body=b"", timeout=1.5: b"EGZUMER0_32_21q\0"
        with self.assertRaises(ValueError):
            L.hello()
        L.txn = lambda cid, body=b"", timeout=1.5: b"F4HWN v5.4.0\0\0\0\0"
        self.assertEqual(L.hello(), "F4HWN v5.4.0")
        self.assertFalse(k5.CAPS["v3"]["power_write"]); self.assertTrue(k5.CAPS["v1"]["power_write"])
        self.assertEqual(set(k5.CAPS["v1"]), set(k5.CAPS["v3"]))          # same flags for every radio type

    def test_v1_unchanged(self):
        L = FakeLink({0x0E80: 7, 0x0E83: 9}, "v1")
        self.assertEqual(L.screen_channels(), (7, 9))


if __name__ == "__main__":
    unittest.main()


class TestV3PowerDecode(unittest.TestCase):
    def test_v3_power_field(self):
        import k5
        b = bytearray(16); b[12] = 0x44
        self.assertEqual(k5.decode_slot(bytes(b), "v3")["power"], "low1")
        b[12] = 0x18
        self.assertEqual(k5.decode_slot(bytes(b), "v3")["power"], "mid")
        self.assertEqual(k5.decode_slot(bytes(b), "v1")["power"], "high")   # v1 meaning unchanged
