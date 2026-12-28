# SDTMF: a synchronous dual-tone audio modem for 2 m FM

SDTMF sends short text messages as pairs of simultaneous audio tones (one of four low tones plus one of four high tones, so 4 bits per symbol)
over an ordinary FM voice channel. Rates are 75, 150 and 300 baud (up to 1200 bit/s raw at 48 kHz sampling). Text is packed to 7 bits per
character, frames carry a preamble, a header and CRCs, and a Reed-Solomon layer (experimental) repairs short dropouts.

Status: experimental, and now working over the air. The modem runs on an [AIOC](https://github.com/skuep/AIOC) (All-In-One-Cable) plugged into a
Quansheng UV-K5 handheld, with a web server on the host computer for messaging, radio settings and file transfer.

## Layout
| Folder | Contents |
|---|---|
| `python/` | reference modem, command-line encoder and decoder, Reed-Solomon, simulations and result tables (see `python/README.md`) |
| `c/` | portable C modem core with a streaming receiver and host tests that check it against the Python reference (see `c/README.md`) |
| `aioc/` | modem firmware for the AIOC: the modem, addressing, listen-before-talk, PTT, radio serial pass-through (see `aioc/README.md`) |
| `web/` | web server: messages, radio settings, file transfer (see `web/README.md`) |
| `radio/` | UV-K5 V3 flasher and a small F4HWN patch that keeps the audio high-pass filters off (see `radio/README.md`) |
| `firmware/` | earlier STM32F407 test application and host tools |
| `docs/` | project overview, Reed-Solomon design and test vectors, validation reports, radio test results, hardware plan |

## Quick start (no hardware)
```
pip install numpy scipy
python3 python/sdtmf_encode.py -t "CQ CQ de TEST" -o hello.wav
python3 python/sdtmf_decode.py hello.wav
sh c/tests/run.sh
cd web && python3 -m unittest
```
Nothing here plays or transmits anything.

## Transmitting
The AIOC firmware built with `make TX=1` and the web server **do key a transmitter**. You need an amateur radio licence that covers what you
send and where, and you are responsible for identification, content and band plan. Test with a dummy load first. The default build is receive
only, and the firmware sends nothing until a valid callsign has been set.

## Honest limits
- The radio results (`docs/RADIO_TESTS.md`) come from two radios at short range on one frequency. They say nothing about range or weak-signal performance.
- Figures in the validation reports are simulation results against simple reference receivers.
- The Reed-Solomon profiles and their identifiers are placeholders, not part of any released standard.
- Station addressing ("DST DE SRC:" at the start of each frame's text) is a convention of this project, not part of the frame format.
- One person's experiment: expect rough edges. One server unit test is known to fail (see `web/README.md`).

Released under the MIT licence (see `LICENSE`). Parts of `aioc/` are adapted from the AIOC project (MIT, Copyright (c) 2022 Simon Kueppers);
the linker scripts and HAL configuration header carry STMicroelectronics' own licence notices.
