"""Radio SETTING CHANGES for the K5 (EEPROM writes), kept apart from the read-only k5.py.

Rules built in:
  * writes only below 0x1E00 (calibration area is never written), 8-byte blocks, offsets multiple of 8;
  * only a short list of fields can be changed (squelch, mic, frequency, bandwidth, power), each range-checked;
  * every apply = full 8 KB backup file first (mode 600), write, READ BACK and compare, then (optional) restart of the radio;
  * nothing here keys the transmitter: the only request ids that can be built are 0x051D (EEPROM write) and 0x05DD (restart).
plan() is pure (no I/O) so the preview can show before/after without touching the radio.
"""
import os, struct, time
import k5

PROTECT_FROM = 0x1E00
EEPROM_SIZE = 0x2000
WRITE_ID, WRITE_REPLY, RESET_ID = 0x051D, 0x051E, 0x05DD
SETTINGS = 0x0E70                       # squelch [1], mic [7]
LIMITS = {"squelch": (0, 9), "mic": (0, 4)}
POWER_BITS = {"low": 0, "mid": 1, "high": 2}


def build_write(off, data, radio_off=None):
    """Validate a write at LOGICAL offset `off`; the frame carries `radio_off` (defaults to `off`, = V1 radios)."""
    if off < 0 or off % 8 or not data or len(data) % 8 or len(data) > 64 or off + len(data) > PROTECT_FROM:
        raise ValueError("write refused: 0x%04X+%d (8-byte blocks, below 0x%04X, max 64 bytes)" % (off, len(data), PROTECT_FROM))
    ro = off if radio_off is None else radio_off
    payload = struct.pack("<HH", WRITE_ID, 8 + len(data)) + struct.pack("<HBBI", ro, len(data), 0, k5.SESSION_TS) + data
    return b"\xAB\xCD" + struct.pack("<H", len(payload)) + k5.xor_obf(payload + struct.pack("<H", k5.crc16(payload))) + b"\xDC\xBA"


def build_reset():
    payload = struct.pack("<HH", RESET_ID, 0)
    return b"\xAB\xCD" + struct.pack("<H", len(payload)) + k5.xor_obf(payload + struct.pack("<H", k5.crc16(payload))) + b"\xDC\xBA"


def check_change(ch, freq_min=144.0, freq_max=148.0):
    """Validate a dict of requested changes; returns the cleaned dict or raises ValueError (message is shown to the user)."""
    out = {}
    for k, v in ch.items():
        if k in LIMITS:
            lo, hi = LIMITS[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError("%s must be a whole number %d..%d" % (k, lo, hi))
            out[k] = v
        elif k == "mhz":
            try:
                f = round(float(v), 5)
            except (TypeError, ValueError):
                raise ValueError("frequency must be a number in MHz")
            if not freq_min <= f <= freq_max:
                raise ValueError("frequency must be %.3f..%.3f MHz" % (freq_min, freq_max))
            if round(f * 100000) % 125 and round(f * 100000) % 250:
                raise ValueError("frequency must sit on the 2.5 kHz step grid")
            out[k] = f
        elif k == "bandwidth":
            if v not in ("narrow", "wide"):
                raise ValueError("bandwidth must be narrow or wide")
            out[k] = v
        elif k == "power":
            if v not in POWER_BITS:
                raise ValueError("power must be low, mid or high")
            out[k] = v
        else:
            raise ValueError("%s cannot be changed from here" % k)
    if not out:
        raise ValueError("nothing to change")
    return out


def plan(settings_block, slot_block, slot_off, ch):
    """settings_block = 8 bytes at 0x0E70, slot_block = 16 bytes at slot_off (TX VFO slot), ch = checked changes.
    Returns (writes [(offset, bytes)], lines [text]) - only blocks that really differ."""
    s, v = bytearray(settings_block), bytearray(slot_block)
    lines = []
    if "squelch" in ch:
        lines.append("squelch %d -> %d" % (s[1], ch["squelch"])); s[1] = ch["squelch"]
    if "mic" in ch:
        lines.append("mic %d -> %d" % (s[7], ch["mic"])); s[7] = ch["mic"]
    if "mhz" in ch:
        old = struct.unpack("<I", bytes(v[0:4]))[0]
        new = round(ch["mhz"] * 100000)
        lines.append("frequency %.5f -> %.5f MHz" % (old / 100000.0, new / 100000.0)); v[0:4] = struct.pack("<I", new)
    if "bandwidth" in ch:
        lines.append("bandwidth %s -> %s" % ("narrow" if v[12] & 2 else "wide", ch["bandwidth"]))
        v[12] = (v[12] | 2) if ch["bandwidth"] == "narrow" else (v[12] & ~2 & 0xFF)
    if "power" in ch:
        lines.append("power %s -> %s" % (k5.POWER.get((v[12] >> 2) & 3, "?"), ch["power"]))
        v[12] = (v[12] & ~0x0C & 0xFF) | (POWER_BITS[ch["power"]] << 2)
    writes = []
    if bytes(s) != bytes(settings_block):
        writes.append((SETTINGS, bytes(s)))
    for i in (0, 8):
        if bytes(v[i:i + 8]) != bytes(slot_block[i:i + 8]):
            writes.append((slot_off + i, bytes(v[i:i + 8])))
    return writes, lines


class K5Writer(k5.K5Link):
    """K5Link plus the guarded write path. Use only from the control session, one change at a time."""
    backup_dir = "eeprom_backups"

    # V3 radio addresses the writer can ever touch (see k5.V3_SEGMENTS); the backup covers exactly these, raw.
    V3_BACKUP_RANGES = ((0x9000, 0x00E0), (0xA000, 0x0170))

    def rx_highpass_off(self):
        """Switch off the radio chip's 300 Hz high-pass filter(s) (REG_2B): they delay and weaken our 450 and 750 Hz tones.
        Dock firmware (v1) and our F4HWN build (v3): receive and transmit, bits 10 and 2. A radio without
        these commands: returns None and is not tried again. Not stored in the radio: a power cycle turns the filters back on.
        -> True if something had to be switched off now, False if it already was."""
        if getattr(self, "no_registers", False):
            return None
        v3 = self.profile == "v3"
        want = 0x0404                   # receive (bit 10) and transmit (bit 2)
        def read():
            if v3:
                return struct.unpack("<BH", self.txn(0x0601, struct.pack("<B", 0x2B))[:3])[1]
            return struct.unpack("<HH", self.txn(0x0851, struct.pack("<HH", 1, 0x2B))[:4])[1]
        try:
            v = read()
        except TimeoutError:
            self.no_registers = True
            return None
        if v & want == want:
            return False
        # register write: this one register, these bits added, nothing else
        cmd, body = (0x0602, struct.pack("<BH", 0x2B, v | want)) if v3 else (0x0850, struct.pack("<HHH", 1, 0x2B, v | want))
        payload = struct.pack("<HH", cmd, len(body)) + body
        frame = b"\xAB\xCD" + struct.pack("<H", len(payload)) + k5.xor_obf(payload + struct.pack("<H", k5.crc16(payload))) + b"\xDC\xBA"
        os.write(self.fd, frame)
        time.sleep(0.2)
        if read() & want != want:
            raise ValueError("the radio did not switch its filter off")
        return True

    def backup(self):
        if self.profile == "v1":
            data = self.eeprom(0, EEPROM_SIZE)
        else:
            data = b"".join(self._eeprom_raw(a, n) for a, n in self.V3_BACKUP_RANGES)
        os.makedirs(self.backup_dir, exist_ok=True)
        path = os.path.join(self.backup_dir, time.strftime("eeprom_%Y%m%d_%H%M%S.bin" if self.profile == "v1" else "eeprom_v3_%Y%m%d_%H%M%S.bin"))
        with open(path, "xb") as f:
            f.write(data)
        os.chmod(path, 0o600)
        return path

    def current_blocks(self):
        """Fresh read of the settings block (0x0E70, 8 bytes) and the TX VFO slot (16 bytes) -> (settings, slot, slot_offset)."""
        st = self.eeprom(SETTINGS, 24)
        scr = self.screen_channels()
        vfo = self.eeprom(0x0EA8, 8)[3]
        vfo = vfo if vfo < 2 else 0
        off = self.slot_addr(scr[vfo], vfo)
        return st[:8], self.eeprom(off, 16), off

    def _send(self, frame):
        import os as _os
        self.open()
        _os.write(self.fd, frame)

    def _write_txn(self, off, data):
        if self.profile != "v1":                 # translate to radio addresses, one write per mapped piece
            build_write(off, data)               # logical validation first
            pos = 0
            for a, n in k5.v3_pieces(off, len(data)):
                self._write_frame(off + pos, data[pos:pos + n], a)
                pos += n
            return
        self._write_frame(off, data, None)

    def _write_frame(self, off, data, radio_off):
        import select, termios
        frame = build_write(off, data, radio_off)
        self.open()
        termios.tcflush(self.fd, termios.TCIFLUSH)
        self.last_cfg_t = time.time()           # a write opens the radio's 6 s no-transmit window
        os.write(self.fd, frame)
        end, buf = time.time() + 3.0, b""
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.2)
            if not r:
                continue
            try:
                d = os.read(self.fd, 4096)
            except (BlockingIOError, InterruptedError):
                continue
            buf += d
            got, buf = k5.split_replies(buf)
            if any(cid == WRITE_REPLY for cid, _ in got):
                return
        raise TimeoutError("no write acknowledgement at 0x%04X" % off)

    def apply(self, writes, restart=True):
        """writes = [(offset, 8-byte-multiple bytes)] already planned. Backup, write, read back, compare, restart."""
        if not writes:
            raise ValueError("nothing to write")
        for off, data in writes:
            build_write(off, data)              # validates every block BEFORE anything is touched
        path = self.backup()
        self.hello()                            # sets the session time stamp the radio expects
        for off, data in writes:
            self._write_txn(off, data)
        for off, data in writes:
            if self.eeprom(off, len(data)) != data:
                raise RuntimeError("read-back differs at 0x%04X (backup: %s)" % (off, path))
        if restart:
            self._send(build_reset())
        return {"backup": path, "blocks": len(writes), "verified": True, "restarted": bool(restart)}
