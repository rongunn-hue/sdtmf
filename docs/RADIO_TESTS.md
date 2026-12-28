# Radio test results (December 2026)

Setup: two Quansheng handhelds (UV-K5 with Dock/EGZUMER firmware, UV-K5 V3 with F4HWN), each on an AIOC running this firmware, 2 m FM, narrow,
300 baud, Reed-Solomon t=1, short range in one building. These results do not measure range or weak-signal performance.

## Early link
The first message was decoded over the air from an AIOC transmission by an SDR receiver, and two-way messaging between the two radios followed.
Things that stopped decoding, worth checking before suspecting software: audio level too low, receive volume knob too high or too low, a
battery-save "asleep" receiver, and a radio left without its battery.

## The 300 Hz high-pass filter
The radio chip (BK4819) has a 300 Hz high-pass filter on receive audio (REG_2B bit 10) and transmit audio (bit 2). With them on, the 450 Hz
tone arrived about 1.7 ms late and about 8 dB down. The high tone group decoded without errors while the low group had roughly 9-14 % symbol
errors, mostly 450 Hz read as 750 Hz. Changing audio level or volume did not help.

With the filters off, in the capture used to compare, wrong low tones fell from 32 to 1.

## File transfer, filters off
4096-byte file, four 128-character packets per key-up:

| direction | packets resent | time |
|---|---|---|
| V3 to V1 | 0 of 50 | about 69 s |
| V1 to V3 | 0 of 50 | about 70 s |

Before the fix, the same transfer lost 11 of 50 packets or more.

## Signal chain advice
Verify the plain things first (volume, battery, cables, power cycle), then record what the receiving AIOC hears (`A<seconds>`) and decode it offline.
