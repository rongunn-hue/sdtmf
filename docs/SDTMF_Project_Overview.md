# SDTMF project overview (as of 2026-12-03)

High-level summary. Detail lives in the files named at the end.

## What it is
SDTMF (Synchronous Dual-Tone Multi-Frequency) is an experimental audio modem for sending short text messages over a 2 m FM
voice radio. Each symbol is two tones sounded together, one from a low group of four and one from a high group of four,
so every symbol carries 4 bits. Rates are 75, 150 and 300 baud. Text is packed to 7 bits per character, and each frame carries
a preamble, a header, a CRC and the data. An optional Reed-Solomon error-correction layer (experimental, not in the standard)
can repair short dropouts.

The goal is a small standalone device, not a PC program: an STM32F407 board (the "ST") with a radio interface (the AIOC)
that receives, decodes, stores and sends these messages.

## The encoding method (short version)
**Symbols.** Two tones sound together for one symbol time. One comes from the low group and one from the high group:

| group | tone 0 | tone 1 | tone 2 | tone 3 |
|---|---|---|---|---|
| low  | 450 Hz | 750 Hz | 1050 Hz | 1350 Hz |
| high | 1650 Hz | 1950 Hz | 2250 Hz | 2550 Hz |

The symbol value is 4 x (low tone number) + (high tone number), so 0-15 and 4 bits per symbol. At 300 baud that is 1200 bit/s
raw, with each symbol 160 samples long at 48 kHz. 150 baud and 75 baud use 320 and 640 samples. The receiver measures the
energy at the eight tones and picks the strongest in each group.
*Compared with AX.25:* a 1200 baud Bell 202 packet sends one bit per symbol on two tones (1200/2200 Hz). SDTMF-300 reaches the same
1200 bit/s with only 300 symbols per second, so each symbol lasts four times longer. In principle that gives more tolerance to short noise
bursts and to timing error. Three rates (75, 150, 300 baud) trade speed for robustness.

**Text.** Characters are plain ASCII, up to 128 per frame. If packing 7 bits per character makes the data shorter (it
usually does), the packed form is sent, otherwise raw ASCII. Packed data is MSB first, zero-padded.
*Compared with AX.25:* AX.25 sends every character as 8 bits. Packing to 7 bits saves 1/8 of the text bits.

**Frame**, in order:

1. Acquisition: 16 symbols alternating two values, for the receiver to find the signal and measure the channel.
2. Sync: 4 fixed symbols marking the exact start.
3. Header: type, sequence number, encoding/FEC byte, character count and byte count, followed by a CRC-8 over the header.
4. Data: the text, followed by a CRC-16 over header and data.
5. Optional (experimental): 2 or 4 Reed-Solomon parity bytes after the CRC-16, so the receiver can repair short dropouts.

Frames may follow each other with no gap, each with its own acquisition and sync. A 128-character packed frame is 260 symbols
(about 0.87 s at 300 baud).
*Compared with AX.25:* AX.25 relies on flag bytes, bit stuffing and a transmitter-keyup delay (TXDELAY) before each burst, and
its 16-bit CRC only detects errors. SDTMF's acquisition symbols are known in advance, so the receiver also uses them to
measure the channel's frequency response and correct for it. The CRCs detect errors and the optional Reed-Solomon bytes can
repair them.

### Advantages over AX.25, in general

| | AX.25 1200 baud (Bell 202) | SDTMF |
|---|---|---|
| Raw bit rate | 1200 bit/s | 1200 bit/s at 300 baud (also 600 and 300 bit/s) |
| Symbol time | 0.83 ms (1 bit) | 3.33 ms (4 bits) |
| Text | 8 bits per character | 7 bits per character when shorter |
| Frame start | flags plus a keyup delay for each burst | 20 known symbols, no gap needed between frames |
| Error handling | CRC detects only (repair needs an add-on such as FX.25) | CRC-8 and CRC-16 detect; optional Reed-Solomon repairs |
| Channel correction | none in the standard | preamble-based correction for tilted or band-limited audio |
| Clock error | bit timing is normally re-derived continuously by the decoder | tolerated at least 1000 ppm with a fixed grid, in simulation |
| Speed choices | normally one rate on 2 m | three selectable rates (75, 150, 300 baud) |

In a worked comparison on the same text (3,029 characters), SDTMF-300 needs about 20.5 s on air, and AX.25 about 24.4 s
with a single keyup, so about 15% less air time. In simulated noise SDTMF-300 needed about 2.2-2.6 dB less signal than a
simple Bell 202 receiver for the same reliability, and the optional Reed-Solomon layer raised survival of a 5 ms
dropout from 13% to about 93%.

**Limits of this comparison.** All of the figures above come from arithmetic and simulation, not from radio tests. The Bell 202
receiver used for comparison was a simple one, and good packet decoders may do better. SDTMF frames do not yet carry
station addresses; adding them would add overhead, so the air-time figure is not strictly like for like. AX.25 is ahead
on maturity, addressing, digipeating and connected-mode acknowledgement, and Bell 202 sits in a narrower audio band
(1.2-2.2 kHz) than SDTMF (450-2550 Hz), which makes SDTMF more sensitive to a narrow radio audio passband. The AX.25 properties are quoted from general knowledge
of the protocol and were not measured here. Radio testing is needed to confirm the advantages.

## How the project got here
1. **Specification.** The standard (Rev 0.5) was written and its vectors, CRCs and tables were checked. One
   inconsistency was found (the packed-versus-raw rule for the test message "AB"), to be fixed in Rev 0.5.1.
2. **Reference modem and simulations (Python).** A reference modulator and demodulator were built and tested against
   simulated noise, FM-discriminator noise, clock error, tone tilt, band limiting and short dropouts. In simulation SDTMF-300
   needed about 2.2-2.6 dB less signal than a simple Bell 202 (the AX.25 packet modulation) receiver, and the
   packing saves about 15% air time. These are simulation results only. No radio was involved.
3. **Receiver improvements.** A receiver that measures the known preamble and corrects for the channel's frequency response
   ("Bq") recovered most of the loss from tilted or band-limited audio. Reed-Solomon repair raised survival of a 5 ms
   dropout from 13% to about 93%. Failures that remained were mostly in the preamble or header, not the payload.
4. **Decision to stop simulating.** After an independent review it was concluded that more experiments would not change
   the design, and work moved to building the device.
5. **Portable C core.** The whole modem (CRCs, packing, Reed-Solomon, framer, transmitter, receiver) was written in C that
   builds on the host and on the ST. On the host it matches the Python reference: identical frames, matching
   waveforms, and the same results on 96 noisy test files.
6. **Streaming receiver.** The first C receiver needed the whole frame in memory (about 187 KB), too much for the ST. A
   streaming version was written (about 21 KB) that takes samples as they arrive and re-locks on every frame, so frames can follow
   each other with no gaps. It gives the same results as the buffered receiver and decodes back-to-back frames with
   odd gaps at all three rates.

## Where it stands now
- **Done and verified:** specification checks, Python reference, simulations, C modem core, streaming receiver, and the
  host-fed test below.
- **Not done:** the audio hardware path on the board (DAC to ADC, then the AIOC over USB), PTT control, and any radio test.
  No transmitter has been keyed at any point.
- **Open items:** Rev 0.6 text, the permanent IDs for the FEC profiles, header protection, timing tracking,
  and an independent Reed-Solomon cross-check.

## The test scenario (what was just proven)
Purpose: show that the real receiver, running on the real board, can decode the real signal and keep the result, before
adding any radio hardware.

```
  Host PC                                      ST board
  ------------------------                     ------------------------------------
  Revelation 1 (KJV text)                      USB serial in
   -> 24 SDTMF frames, 300 baud                 -> streaming receiver (C, in RAM)
   -> WAV file, 21 s, 48 kHz                    -> frames decoded, CRC checked
   -> sent over USB serial  ---------------->   -> text assembled in RAM
      (stands in for the AIOC)                  -> written to the SD card as a file
                                                   (SANDBOX-labelled card only)
```

What happened:

- The WAV (21.0 s, 1,008,320 samples) was sent in two ways: as fast as the link allows (6.9 s) and paced at the true
  48 kHz rate (21.0 s).
- The ST decoded **24 of 24 frames**, no missing frames, and the 3,029-character text matched the original exactly
  (same checksum). It was stored on the SD card as REV1.TXT and REV2.TXT; every sector was read back and compared.
- CPU load on the ST: about **18% on average**; the busiest chunk used about **68%** of its time window (the chunk where a
  frame finishes and the checks run). The receiver kept up at real-time pace.
- All working data stays in RAM. The ST's flash is not written at run time. Only the SD card is written, and only if its
  label is SANDBOX.
- The board runs the test program from the SD card's APP.BIN, so it survives a reset (tested).

What this does not prove: the AIOC USB audio path, PTT, radio noise, filtering, levels or deviation, or how much extra CPU
the USB audio will take.

## Next steps
1. DAC to ADC loopback on the board, no radio (wiring to be checked first).
2. USB host for the AIOC (audio in and out, PTT control).
3. Radio tests, only when explicitly authorised.

## Where things are
- Hardware plan: `docs/HARDWARE_PLAN.md`
- Python reference, encoder, decoder and simulations: `python/` (reports in `docs/`, result tables in `python/results/`)
- Demo audio: generate with `python/sdtmf_encode.py`
- C modem core and tests: `c/`
- STM32 test app and host tools: `firmware/`
