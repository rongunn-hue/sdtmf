# One front end, several radios (design, 2026-12-17)

## Setup (FINAL, corrected 2026-12-17)
- The server is a single-radio product: every user runs it on their own machine with their own ONE radio. Nobody opens another person's server; nothing is shared between installations.
- The author's two machines (one radio of each type) are only a test rig so real text can be sent between two real radios.
- Because other users will own either radio type, the radio-type differences are hidden inside k5.py/k5write.py profiles ("v1" Dock/EGZUMER K5, "v3" F4HWN K5 V3) and advertised through status()["caps"]; the URL interface and JSON are identical for both types.
- Earlier drafts today (one server per radio, a registry, remote nodes, multi-station routing, multi-site) were misreadings and are dropped; none was built.

## What the server and the front end may use (the unified command set)
| command | wire request(s) | v1 | v3 |
|---|---|---|---|
| status (freq, mod, bandwidth, power, squelch, mic, batsav, TX VFO, channel, battery) | hello 0x0514, EEPROM read 0x051B, battery 0x0529 | yes | yes |
| RSSI | 0x0527 (via the AIOC 'R' command) | yes | yes |
| change squelch / mic / frequency / bandwidth | EEPROM write 0x051D + restart 0x05DD, planned and verified in k5write.py | yes | yes |
| change power | EEPROM write | yes | NOT YET (V3 power field is a different 3-bit enum) |
| key press, LCD dump, GPIO (flashlight), BK4819 registers | Dock-only 0x0801 / 0x0803 / 0x0860-61 / 0x0850-51 | firmware has them (server does not use them yet) | NOT YET (not in the V3 firmware) |
status() returns "profile" and "caps" (k5.CAPS); callers decide from the caps flags, never from the profile name.

## Where the differences are hidden
1. Host side (done): k5.py/k5write.py translate the server's logical (V1) EEPROM addresses to the V3 radio's addresses (V3_SEGMENTS), handle the V3's 16-bit screen-channel fields and first VFO channel (1024), keep the calibration unreachable, and build the right backup for each type.
2. Firmware side (planned): port the Dock-only commands into our V3 build with the SAME ids and byte formats as the Dock firmware, so any tool that talks to radio #1 talks to the V3 unchanged. Then flip the matching CAPS flags to True, test each on the radio.

## Rules
- A feature exists for the front end only when its caps flag is true; otherwise the server answers with a clear error.
- A new radio type = a new profile in k5.py (address map, constants, caps) + tests; the web code does not change.
- Never write outside the mapped segments; calibration is never written.
