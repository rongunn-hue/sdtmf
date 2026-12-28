"""Pure checks on the radio snapshot: what the status bar warns about. (Blocking of arm/send uses the same list in stage 4.)"""


def warnings(radio, cfg):
    """radio = dict from k5.K5Link.status() plus 'up'; cfg = config dict. Returns a list of warning strings."""
    if not radio.get("up"):
        return ["radio not answering"]
    w = []
    exp = cfg.get("expected_mhz")
    if exp is not None and abs(radio["mhz"] - float(exp)) > 0.0005:
        w.append("radio is on %.3f MHz, expected %.3f" % (radio["mhz"], float(exp)))
    eb = cfg.get("expected_bandwidth")
    if eb and radio["bandwidth"] != eb:
        w.append("radio bandwidth is %s, expected %s" % (radio["bandwidth"], eb))
    em = cfg.get("expected_mod")
    if em and radio["mod"] != em:
        w.append("radio modulation is %s, expected %s" % (radio["mod"], em))
    lb = cfg.get("low_battery_raw")
    if lb is not None and radio["battery_raw"] < int(lb):
        w.append("battery low (raw %d, limit %d)" % (radio["battery_raw"], int(lb)))
    return w
