import unittest
from checks import warnings
CFG = {"expected_mhz": 146.490, "expected_bandwidth": "narrow", "expected_mod": "FM", "low_battery_raw": 1900}
R = {"up": True, "mhz": 146.49, "bandwidth": "narrow", "mod": "FM", "battery_raw": 2037}


class T(unittest.TestCase):
    def test_ok(self): self.assertEqual(warnings(R, CFG), [])
    def test_down(self): self.assertEqual(warnings({"up": False}, CFG), ["radio not answering"])
    def test_freq(self): self.assertEqual(len(warnings(dict(R, mhz=146.52), CFG)), 1)
    def test_bw(self): self.assertEqual(len(warnings(dict(R, bandwidth="wide"), CFG)), 1)
    def test_mod(self): self.assertEqual(len(warnings(dict(R, mod="AM"), CFG)), 1)
    def test_battery(self): self.assertEqual(len(warnings(dict(R, battery_raw=1800), CFG)), 1)
    def test_battery_unset(self): self.assertEqual(warnings(dict(R, battery_raw=1), dict(CFG, low_battery_raw=None)), [])
    def test_several(self): self.assertEqual(len(warnings(dict(R, mhz=147.0, bandwidth="wide", mod="AM", battery_raw=1), CFG)), 4)


if __name__ == "__main__":
    unittest.main()
