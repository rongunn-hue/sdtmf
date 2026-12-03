# SDTMF Rev 0.5 reference modem: AWGN validation (simulation only)

Status: experimental, informative. Not part of the standard. 2 December 2026.

## Method
- Code: `sdtmf05.py` (modem, framer, parser) and `sim2.py` (sweep). Python 3, numpy 2.2.6. Run `python3 sim2.py 1000 out.csv`.
- Frame: 128 characters of 'CQ CQ CQ DE TEST ...', packed ASCII (M=112), profile 0, 260 symbols = 1040 bits. Bell 202 AFSK carries the same 1040 bits (mark 1200 Hz = 1, space 2200 Hz = 0, continuous phase, 40 samples/bit).
- Sample rate 48 kHz. Random start offset 0-1999 samples per trial. Gain 0.4 per tone (SDTMF) / 0.4*sqrt(2) (AFSK).
- SNR = mean-square power of the active waveform / mean-square power of the noise after a brick-wall 300-3000 Hz filter, scaled exactly per trial. Seed = CRC32 of mode+SNR, plus trial index.
- Receivers: SDTMF = per-symbol 8-tone DFT-bin energy, strongest tone per group, blind search of 8 start offsets per symbol, exact 8-symbol acquisition-tail+sync match. AFSK = two-bin non-coherent energy detector (1200 and 2200 Hz are not orthogonal over a bit), 8 offsets x 4 nibble phases, same parser.
- 1000 trials per point. Zero failures in 1000 trials = about 0.3% upper bound (95%). Genie BER/SER/run length are measured at the true offset.
- Not modelled: FM threshold, pre/de-emphasis, filtering, clock error, clipping, fading, bursts, PTT/settling. No radio was involved.

## Results (columns: frames ok %, failure counts by class out of 1000, BER, symbol error rate, longest symbol-error run)

### SDTMF-75

| SNR dB | ok % | no sync | header | payload CRC | undetected | BER | SER | max run |
|---|---|---|---|---|---|---|---|---|
| -4.0 | 0.0 | 332 | 360 | 308 | 0 | 0.02229 | 0.06602 | 4 |
| -3.5 | 0.0 | 204 | 316 | 480 | 0 | 0.01455 | 0.04338 | 4 |
| -3.0 | 0.0 | 138 | 214 | 648 | 0 | 0.00947 | 0.02811 | 3 |
| -2.5 | 1.2 | 80 | 108 | 800 | 0 | 0.00561 | 0.01676 | 3 |
| -2.0 | 10.0 | 27 | 65 | 808 | 0 | 0.00290 | 0.00864 | 2 |
| -1.5 | 30.2 | 16 | 20 | 662 | 0 | 0.00145 | 0.00440 | 3 |
| -1.0 | 56.6 | 8 | 9 | 417 | 0 | 0.00069 | 0.00207 | 1 |
| -0.5 | 81.8 | 2 | 4 | 176 | 0 | 0.00028 | 0.00087 | 1 |
| 0.0 | 94.1 | 0 | 2 | 57 | 0 | 0.00013 | 0.00038 | 1 |
| 0.5 | 98.2 | 0 | 0 | 18 | 0 | 0.00003 | 0.00010 | 1 |
| 1.0 | 99.4 | 0 | 0 | 6 | 0 | 0.00002 | 0.00005 | 1 |
| 1.5 | 99.9 | 0 | 0 | 1 | 0 | 0.00000 | 0.00001 | 1 |
| 2.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 1 |
| 2.5 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |
| 3.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |

### SDTMF-150

| SNR dB | ok % | no sync | header | payload CRC | undetected | BER | SER | max run |
|---|---|---|---|---|---|---|---|---|
| -1.0 | 0.0 | 278 | 410 | 312 | 0 | 0.02205 | 0.06500 | 4 |
| -0.5 | 0.0 | 193 | 306 | 501 | 0 | 0.01447 | 0.04322 | 4 |
| 0.0 | 0.3 | 109 | 213 | 675 | 0 | 0.00899 | 0.02674 | 3 |
| 0.5 | 1.3 | 54 | 107 | 826 | 0 | 0.00531 | 0.01583 | 3 |
| 1.0 | 11.4 | 26 | 51 | 809 | 0 | 0.00278 | 0.00830 | 2 |
| 1.5 | 37.3 | 12 | 24 | 591 | 0 | 0.00148 | 0.00434 | 2 |
| 2.0 | 63.3 | 3 | 4 | 360 | 0 | 0.00068 | 0.00205 | 2 |
| 2.5 | 84.9 | 4 | 3 | 144 | 0 | 0.00030 | 0.00092 | 1 |
| 3.0 | 95.6 | 0 | 1 | 43 | 0 | 0.00010 | 0.00028 | 1 |
| 3.5 | 98.9 | 0 | 0 | 11 | 0 | 0.00004 | 0.00010 | 1 |
| 4.0 | 99.7 | 1 | 0 | 2 | 0 | 0.00001 | 0.00004 | 1 |
| 4.5 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 1 |
| 5.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |

### SDTMF-300

| SNR dB | ok % | no sync | header | payload CRC | undetected | BER | SER | max run |
|---|---|---|---|---|---|---|---|---|
| 2.0 | 0.0 | 252 | 333 | 415 | 0 | 0.02047 | 0.06083 | 4 |
| 2.5 | 0.0 | 120 | 265 | 615 | 0 | 0.01346 | 0.03980 | 3 |
| 3.0 | 0.4 | 83 | 149 | 764 | 0 | 0.00846 | 0.02526 | 3 |
| 3.5 | 3.7 | 34 | 98 | 831 | 0 | 0.00482 | 0.01441 | 2 |
| 4.0 | 17.5 | 23 | 44 | 758 | 0 | 0.00266 | 0.00803 | 2 |
| 4.5 | 44.3 | 7 | 23 | 527 | 0 | 0.00139 | 0.00409 | 2 |
| 5.0 | 73.8 | 5 | 11 | 246 | 0 | 0.00061 | 0.00183 | 2 |
| 5.5 | 89.7 | 1 | 5 | 97 | 0 | 0.00024 | 0.00075 | 1 |
| 6.0 | 97.4 | 0 | 1 | 25 | 0 | 0.00010 | 0.00027 | 1 |
| 6.5 | 99.3 | 0 | 2 | 5 | 0 | 0.00003 | 0.00011 | 1 |
| 7.0 | 99.8 | 0 | 1 | 1 | 0 | 0.00000 | 0.00001 | 1 |
| 7.5 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00001 | 1 |
| 8.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |
| 8.5 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |
| 9.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 0 |

### Bell 202 AFSK 1200

| SNR dB | ok % | no sync | header | payload CRC | undetected | BER | SER | max run |
|---|---|---|---|---|---|---|---|---|
| 2.0 | 0.0 | 775 | 222 | 3 | 0 | 0.07478 | - | - |
| 3.0 | 0.0 | 535 | 403 | 62 | 0 | 0.04546 | - | - |
| 4.0 | 0.0 | 272 | 427 | 301 | 0 | 0.02488 | - | - |
| 5.0 | 0.0 | 87 | 239 | 674 | 0 | 0.01169 | - | - |
| 6.0 | 2.2 | 29 | 60 | 889 | 0 | 0.00442 | - | - |
| 7.0 | 39.4 | 5 | 7 | 594 | 0 | 0.00140 | - | - |
| 8.0 | 90.1 | 0 | 1 | 98 | 0 | 0.00031 | - | - |
| 9.0 | 99.4 | 0 | 0 | 6 | 0 | 0.00005 | - | - |
| 10.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00001 | - | - |
| 11.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |
| 12.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |
| 13.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |
| 14.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |
| 15.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |
| 16.0 | 100.0 | 0 | 0 | 0 | 0 | 0.00000 | - | - |

## Summary (interpolated from the tables above)

| Mode | 50% frames | 99% frames | 100% observed (0/1000) |
|---|---|---|---|
| SDTMF-75 | about -1.2 dB | about 1.0 dB | 2.0 dB |
| SDTMF-150 | about 1.8 dB | about 3.5 dB | 4.5 dB |
| SDTMF-300 | about 4.7 dB | about 6.5 dB | 7.5 dB |
| AFSK 1200 | about 7.2 dB | about 9.0 dB | 10.0 dB |

## Observations
- Each halving of symbol rate buys about 3 dB.
- SDTMF-300 and AFSK carry the same bits in the same time; in this simulation SDTMF-300 reaches the same frame success about 2.5 dB lower. This is a result for this receiver, this noise model and this equal-total-power definition, not an established advantage; a better AFSK demodulator, an FM channel, or a different power definition could change it.
- Near the 50% point about 70-80% of failures are payload CRC failures; sync and header failures grow only deeper in the failing region. 0 undetected errors in 58,000 frames.
- Symbol errors are isolated (longest run 4 at the worst points, 1-2 near thresholds), as expected for white noise. Burst behaviour needs a channel model with fading/impulse noise.
- No conclusion about FEC, compression, or FM performance follows from this data.
