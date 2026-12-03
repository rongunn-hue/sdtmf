# SDTMF: a synchronous dual-tone audio modem for 2 m FM

SDTMF sends short text messages as pairs of simultaneous audio tones (one of four low tones plus one of four high tones, so 4 bits per symbol)
over an ordinary FM voice channel. Rates are 75, 150 and 300 baud (up to 1200 bit/s raw at 48 kHz sampling). Text is packed to 7 bits per
character, frames carry a preamble, a header and CRCs, and an optional Reed-Solomon layer (experimental) repairs short dropouts.

Status: experimental. Results so far come from simulation and from tests that feed audio files to a microcontroller. No radio tests have been done.

## Layout
| Folder | Contents |
|---|---|
| `python/` | reference modem, command-line encoder and decoder, Reed-Solomon, simulations and result tables (see `python/README.md`) |
| `c/` | portable C modem core with a streaming receiver and host tests that check it against the Python reference (see `c/README.md`) |
| `firmware/` | STM32F407 test application and host tools |
| `docs/` | project overview, Reed-Solomon design and test vectors, validation reports, hardware plan |

## Quick start
```
pip install numpy scipy
python3 python/sdtmf_encode.py -t "CQ CQ de TEST" -o hello.wav
python3 python/sdtmf_decode.py hello.wav
sh c/tests/run.sh
```
The first two commands write and read a WAV file; nothing is played or transmitted. The last builds the C core with sanitizers and runs the tests.

## Honest limits
- Performance figures are simulation results against simple reference receivers. Radio tests are needed to confirm them.
- The Reed-Solomon profiles and their identifiers are placeholders, not part of any released standard.
- Station addressing and identification are not part of the frame format yet.
- No code in this repository keys a transmitter. Anyone transmitting over amateur radio must follow the rules for their licence.

Released under the MIT licence (see `LICENSE`).
