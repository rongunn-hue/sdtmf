# SDTMF web server

Plain Python 3 (standard library only), Linux. One server drives one AIOC and one radio; you use it from a browser.

```
python3 server.py --init     # asks for a password and your callsign, writes config.json
python3 server.py            # http://127.0.0.1:8080/ ; edit "listen" in config.json to open it to your LAN
python3 server.py --demo     # simulated traffic, no hardware
```
It is meant for a private network: plain HTTP, one shared password. Do not expose it to the internet.

## What it does
- Any number of browsers can watch; one at a time holds control. Transmitting needs control **and** arming; it disarms by itself on logout,
  lost connection, unplugged AIOC or inactivity.
- Messages: addressed to a callsign, `CQ` or `ALL`; long ones are split into bursts. Separate windows for messages to you and all traffic, with a capture switch.
- Radio: reads frequency, mode, squelch, signal strength and battery; changes a few settings (writes are backed up, verified and never touch calibration).
- File transfer (up to 4096 bytes): base85 in numbered packets, four full packets per key-up; the receiver asks only for the packets it
  missed; SHA-256 is checked at the end. Receiving is off unless `config.json` has `"file_receive": true`.
- Switches the radio chip's 300 Hz audio high-pass filters off (`"rx_highpass_off"`), which matters a great deal: see `docs/RADIO_TESTS.md`.
  This needs the Dock/EGZUMER firmware, or the patched F4HWN build in `radio/`.
- Message text and file packets are not written to the logs unless `"log_traffic"` is true.

Radios supported: UV-K5 with Dock/EGZUMER firmware, and UV-K5 V3 with F4HWN built with the extra serial commands (`radio/README.md`).
`RADIO_API.md` describes how the two are presented as one.

## Tests
`python3 -m unittest` from this folder. Known failure: `test_server_radio.T.test_plan_and_apply` still expects the radio to restart at once
after a settings write; the server now waits 20 s first, because an immediate restart loses the write on the V3.
