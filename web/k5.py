"""READ-ONLY Quansheng K5 (Dock/EGZUMER firmware) link through the AIOC radio port (if02). Standard library only.

Protocol (verified earlier against the firmware source and the real radio; see the Dock firmware's app/uart.c):
  frame   = AB CD | len u16 LE | payload | DC BA ; payload = id u16 | inner_len u16 | body
  PC -> radio : (payload + CRC16/XMODEM) XORed with a fixed 16-byte key
  radio -> PC : payload XORed with the key, then 2 plain pad bytes (frame length = len + 8)
SAFETY: only three request ids can be built here: hello (0x0514), EEPROM READ (0x051B), battery (0x0529).
Nothing in this module can write the EEPROM, a register or a GPIO, press a key, or transmit. (Radio writes come in a later
stage as a separate, backed-up and verified path.) The AIOC forwards radio data only while DTR is high: open() raises DTR.
"""
import fcntl, os, select, struct, termios, time, tty

KEY = bytes([0x16, 0x6C, 0x14, 0xE6, 0x2E, 0x91, 0x0D, 0x40, 0x21, 0x35, 0xD5, 0x40, 0x13, 0x03, 0xE9, 0x80])
SESSION_TS = 1                      # any value except 0x12345678 (the Dock "remote UI" magic)
ALLOWED_REQUESTS = {0x0514: 0x0515, 0x051B: 0x051C, 0x0529: 0x052A, 0x0851: 0x0951, 0x0601: 0x0601}     # request id -> its reply id (0x0851 / 0x0601: read a radio-chip register, Dock / our F4HWN build)
FREQ_CHANNEL_FIRST = 200            # channel numbers 200.. are the VFO bands
VFO_BASE = 0x0C80                   # 16-byte slots, A/B pairs per band
MR_BASE = 0x0000                    # memory channel n is at n*16


def crc16(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def xor_obf(data):
    return bytes(b ^ KEY[i % 16] for i, b in enumerate(data))


def build_request(cmd_id, body=b""):
    if cmd_id not in ALLOWED_REQUESTS:
        raise ValueError("request 0x%04X is not allowed in this module (read-only)" % cmd_id)
    payload = struct.pack("<HH", cmd_id, len(body)) + body
    return b"\xAB\xCD" + struct.pack("<H", len(payload)) + xor_obf(payload + struct.pack("<H", crc16(payload))) + b"\xDC\xBA"


def split_replies(buf):
    """-> ([(cmd_id, body), ...], leftover bytes) for every complete radio->PC frame in buf."""
    out = []
    while True:
        i = buf.find(b"\xAB\xCD")
        if i < 0:
            return out, buf[-1:]
        buf = buf[i:]
        if len(buf) < 4:
            return out, buf
        n = struct.unpack("<H", buf[2:4])[0]
        if len(buf) < n + 8:
            return out, buf
        fr, buf = buf[:n + 8], buf[n + 8:]
        if fr[-2:] != b"\xDC\xBA":
            buf = fr[2:] + buf          # false start: resync after the marker
            continue
        p = xor_obf(fr[4:4 + n])
        if len(p) >= 4:
            cid, inner = struct.unpack("<HH", p[:4])
            out.append((cid, p[4:4 + inner]))


# ---------------------------------------------------------------- radio profiles (pure, tested)
# The server always works in the V1 ("Dock/EGZUMER on the DP32G030 K5") EEPROM address space.
#   profile "v1": real I2C EEPROM, addresses used as they are.
#   profile "v3": F4HWN Fusion on the UV-K5 V3 (PY32F071). Its "EEPROM" is emulated in SPI flash with a different address map,
#                 16-bit screen-channel fields and 1024 memory channels (first VFO channel = 1024). Mapping read from the firmware
#                 source (App/driver/eeprom_compat.c and App/settings.c, tag v5.4.0): only the ranges the server uses are mapped;
#                 calibration (V3 0xB000..0xB1FF) and everything else is unreachable from here by design.
PROFILES = {"v1": {"freq_first": 200}, "v3": {"freq_first": 1024}}
# What each radio type can do TODAY through this module's host side (reported in status() as "caps"; the front end and any
# other server code decide from these flags, never from the profile name). Flip a flag only when it is implemented AND tested.
CAPS = {
    "v1": {"eeprom_read": True, "eeprom_write": True, "power_write": True,  "battery": True, "rssi": True,
           "key_press": True,  "lcd_dump": True,  "gpio": True,  "registers": True},     # Dock/EGZUMER firmware has them (not all wired into the server)
    "v3": {"eeprom_read": True, "eeprom_write": True, "power_write": False, "battery": True, "rssi": True,
           "key_press": False, "lcd_dump": False, "gpio": False, "registers": False},    # F4HWN Fusion + our extra-UART build
}
V3_SEGMENTS = (            # (logical start, logical end, radio address)
    (0x0000, 0x0C80, 0x0000),   # memory channels: identity (channel * 16)
    (0x0C80, 0x0D60, 0x9000),   # 7 bands x A/B VFO slots
    (0x0E70, 0x0E80, 0xA000),   # settings block 1 (squelch [1], mic [7]) + block 2 (battery save [0x0B])
    (0x0E80, 0x0E90, 0xA010),   # screen channels (V3: 8 x uint16)
    (0x0E90, 0x0EE0, 0xA0A8),   # settings incl. TX VFO at logical 0x0EA8 [3]
)


def v3_pieces(off, n):
    """Logical range -> [(radio_address, length)], split at segment ends. Raises ValueError if any part is not mapped."""
    out, end = [], off + n
    while off < end:
        for lo, hi, base in V3_SEGMENTS:
            if lo <= off < hi:
                k = min(end, hi) - off
                out.append((base + (off - lo), k)); off += k
                break
        else:
            raise ValueError("logical EEPROM address 0x%04X is not mapped on the V3 radio" % off)
    return out


# ---------------------------------------------------------------- decoding (pure, tested)
MOD = {0: "FM", 1: "AM", 2: "USB"}
POWER = {0: "low", 1: "mid", 2: "high"}   # only 0 = low is verified on this radio; the others are the stock K5 meaning


POWER_V3 = {0: "user", 1: "low1", 2: "low2", 3: "low3", 4: "low4", 5: "low5", 6: "mid", 7: "high"}   # F4HWN: bits 4:2 of byte 12 (read from its source)


def decode_slot(b, profile="v1"):
    """16-byte VFO/channel slot -> dict. freq in 10 Hz units; byte 11 high nibble = modulation; byte 12 bit1 = narrow, bits 3:2 = power."""
    freq = struct.unpack("<I", bytes(b[0:4]))[0]
    return {"mhz": freq / 100000.0, "mod": MOD.get((b[11] >> 4) & 15, "mod%d" % ((b[11] >> 4) & 15)),
            "bandwidth": "narrow" if (b[12] >> 1) & 1 else "wide", "power": (POWER_V3.get((b[12] >> 2) & 7) if profile == "v3" else POWER.get((b[12] >> 2) & 3, "p%d" % ((b[12] >> 2) & 3)))}


def slot_address(channel, vfo, profile="v1"):
    """Logical address of the 16-byte slot of a screen channel. vfo 0 = A, 1 = B."""
    first = PROFILES[profile]["freq_first"]
    if channel >= first:
        return VFO_BASE + 16 * ((channel - first) * 2 + vfo)
    return MR_BASE + 16 * channel


class K5Link:
    def __init__(self, path, profile="v1"):
        if profile not in PROFILES:
            raise ValueError("unknown radio profile %r" % profile)
        self.path, self.fd, self.profile = path, None, profile

    def open(self):
        if self.fd is not None:
            return
        fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(fd)
            a = termios.tcgetattr(fd)
            a[4] = a[5] = termios.B38400
            termios.tcsetattr(fd, termios.TCSANOW, a)
            fcntl.ioctl(fd, termios.TIOCMBIS, struct.pack("I", termios.TIOCM_DTR))
        except Exception:
            os.close(fd)
            raise
        self.fd = fd
        time.sleep(0.3)

    def close(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, termios.TIOCMBIC, struct.pack("I", termios.TIOCM_DTR))   # the AIOC must see the port as closed
            except OSError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    # The V3 (F4HWN) firmware DISABLES TRANSMIT for 6 s after each of these commands (gSerialConfigCountDown_500ms = 12 in app/uart.c).
    CFG_WINDOW_IDS = (0x0514, 0x051B, 0x051D, 0x052F)
    last_cfg_t = 0.0

    def txn(self, cmd_id, body=b"", timeout=1.5):
        """Send one allowed request, return the reply body (raises TimeoutError / OSError)."""
        frame = build_request(cmd_id, body)
        if cmd_id in self.CFG_WINDOW_IDS:
            self.last_cfg_t = time.time()
        want = ALLOWED_REQUESTS[cmd_id]
        self.open()
        termios.tcflush(self.fd, termios.TCIFLUSH)
        os.write(self.fd, frame)
        end, buf = time.time() + timeout, b""
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.2)
            if not r:
                continue
            try:
                d = os.read(self.fd, 4096)
            except (BlockingIOError, InterruptedError):
                continue
            if not d:
                raise OSError("end of file")
            buf += d
            got, buf = split_replies(buf)
            for cid, b in got:
                if cid == want:
                    return b
        raise TimeoutError("no reply to 0x%04X" % cmd_id)

    def hello(self):
        b = self.txn(0x0514, struct.pack("<I", SESSION_TS))
        ver = b[:16].split(b"\0")[0].decode("ascii", "replace")
        # Safety: the V3 address translation must never be used on a radio that is not running the V3 firmware.
        if self.profile == "v3" and not ver.startswith("F4HWN"):
            raise ValueError("config says radio type v3 but the radio reports %r" % ver)
        self.version = ver
        return ver

    def _eeprom_raw(self, off, n):
        """Read n bytes at a RADIO address (no translation)."""
        data = b""
        while len(data) < n:
            o, k = off + len(data), min(64, n - len(data))
            r = self.txn(0x051B, struct.pack("<HBBI", o, k, 0, SESSION_TS))
            if len(r) < 4 + k:
                raise OSError("short EEPROM reply at 0x%04X" % o)
            data += r[4:4 + k]
        return data

    def eeprom(self, off, n):
        """Read n bytes at a LOGICAL (V1) address; translated for the V3 profile."""
        if off < 0 or n < 1 or off + n > 0x2000:
            raise ValueError("outside the 8 KB EEPROM")
        if self.profile == "v1":
            return self._eeprom_raw(off, n)
        return b"".join(self._eeprom_raw(a, k) for a, k in v3_pieces(off, n))

    def slot_addr(self, channel, vfo):
        if self.profile == "v3" and 200 <= channel < PROFILES["v3"]["freq_first"]:
            raise ValueError("memory channel %d is outside the 0..199 range supported on the V3 profile" % channel)
        return slot_address(channel, vfo, self.profile)

    def screen_channels(self):
        """(channel shown on VFO A, on VFO B)."""
        if self.profile == "v1":
            s = self.eeprom(0x0E80, 8)
            return s[0], s[3]
        d = struct.unpack("<8H", self.eeprom(0x0E80, 16))     # V3: Screen[0]=d[0], Mr[0]=d[1], Freq[0]=d[2], Screen[1]=d[3] ...
        # blank/invalid (a radio whose settings were never saved) -> the firmware's own default: 400 MHz band VFO (first VFO channel + 5)
        ok = lambda c: c < PROFILES["v3"]["freq_first"] + 7
        return (d[0] if ok(d[0]) else 1029), (d[3] if ok(d[3]) else 1029)

    def battery(self):
        v, c = struct.unpack("<HH", self.txn(0x0529)[:4])
        return v, c

    def status(self):
        """One read-only snapshot of the radio: version, TX VFO frequency/modulation/bandwidth/power, squelch, mic, battery."""
        ver = self.hello()
        s = self.eeprom(0x0E70, 16)               # 0E70..0E7F: squelch [1], mic [7], battery save [0x0B]
        sq, mic, batsav = s[1], s[7], s[0x0B]
        scr = self.screen_channels()
        txvfo = self.eeprom(0x0EA8, 8)[3]
        txvfo = txvfo if txvfo < 2 else 0
        slot = decode_slot(self.eeprom(self.slot_addr(scr[txvfo], txvfo), 16), self.profile)
        v, c = self.battery()
        slot.update({"profile": self.profile, "caps": CAPS[self.profile], "version": ver, "squelch": sq, "mic": mic, "batsav": batsav, "tx_vfo": "AB"[txvfo],
                     "channel": scr[txvfo], "battery_raw": v, "current_raw": c})
        return slot
