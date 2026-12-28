"""Link to the AIOC command port (if00). Standard library only (termios), auto-reconnect.

STAGE 2: the port is opened read/write, but send() accepts ONLY these exact commands:
    R   ask the radio for its RSSI (read-only)        L1 / L0   audio level report on / off
Anything else (M, D0, K, Q, H, V, X, ...) raises ValueError before a byte is written, so this module cannot transmit.
The transmit commands arrive in a later stage with their own guarded path and the arm button.
"""
import os, select, termios, threading, time, tty
import glob

ALLOWED = ("R", "L0", "L1")
def find_port(iface):
    """The serial port of the first AIOC found: iface "if00" = modem commands, "if02" = radio serial."""
    found = sorted(glob.glob("/dev/serial/by-id/*AIOC*-" + iface))
    return found[0] if found else "/dev/serial/by-id/AIOC-not-found-" + iface


TX_EXACT = ("D0", "D1", "X", "U", "Q0", "Q1")        # arm / disarm, abort, status, listen-before-talk on/off


def valid_tx_command(cmd):
    """The ONLY transmit-related commands the server may ever write to the AIOC (checked again here, not just by the caller):
    D0 D1 X U Q0 Q1 | K<callsign> | H<1-511> | V<1-100> | T<100-2000 ms key-up lead> | M<dst> <text> | N<dst> <text>   (text printable ASCII)."""
    import compose
    if not isinstance(cmd, str) or not cmd or len(cmd) > 990 or "\n" in cmd or "\r" in cmd:
        return False
    if cmd in TX_EXACT:
        return True
    c, arg = cmd[0], cmd[1:]
    if c == "K":
        return compose.valid_call(arg)
    if c in "HVTG":
        return arg.isdigit() and ({"H": 1, "V": 1, "T": 100, "G": 50}[c] <= int(arg) <= {"H": 511, "V": 100, "T": 2000, "G": 1000}[c])
    if c in "MN":
        dst, sp, text = arg.partition(" ")
        return bool(sp) and compose.valid_dst(dst) and all(32 <= ord(ch) <= 126 for ch in text)
    return False


class AiocLink(threading.Thread):
    def __init__(self, path, on_line, on_state):
        super().__init__(daemon=True)
        self.path, self.on_line, self.on_state = path, on_line, on_state
        self._halt = threading.Event()
        self.connected = False
        self.fd = None
        self.wlock = threading.Lock()

    def stop(self):
        self._halt.set()

    def send(self, cmd):
        if cmd not in ALLOWED:
            raise ValueError("command %r is not allowed (stage 2 allows only %s)" % (cmd, ", ".join(ALLOWED)))
        with self.wlock:
            if self.fd is None:
                return False
            try:
                os.write(self.fd, (cmd + "\n").encode())
                return True
            except OSError:
                return False

    def send_tx(self, cmd):
        """Write one validated transmit-path command (see valid_tx_command). Only the TX queue and the arm logic call this."""
        if not valid_tx_command(cmd):
            raise ValueError("transmit command %r refused" % cmd[:40])
        with self.wlock:
            if self.fd is None:
                return False
            try:
                os.write(self.fd, (cmd + "\n").encode())
                return True
            except OSError:
                return False

    def _set(self, ok):
        if ok != self.connected:
            self.connected = ok
            self.on_state(ok)

    def run(self):
        while not self._halt.is_set():
            fd = None
            try:
                fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                tty.setraw(fd)
                termios.tcflush(fd, termios.TCIFLUSH)
                self.fd = fd
                self._set(True)
                buf = b""
                while not self._halt.is_set():
                    r, _, _ = select.select([fd], [], [], 1.0)
                    if not r:
                        if not os.path.exists(self.path):
                            raise OSError("device gone")
                        continue
                    try:
                        data = os.read(fd, 4096)
                    except (BlockingIOError, InterruptedError):
                        continue                     # select said readable but nothing was there: not a disconnect
                    if not data:
                        raise OSError("end of file")
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        self.on_line(line.decode("ascii", "replace").rstrip("\r"))
            except (OSError, termios.error):
                pass
            finally:
                with self.wlock:
                    self.fd = None
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                self._set(False)
            self._halt.wait(2.0)
