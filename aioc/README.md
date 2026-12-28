# SDTMF firmware for the AIOC

Runs the modem on the AIOC's microcontroller (STM32F302 class). Version 0.10.1.

## Build
It borrows CMSIS, HAL, start-up code and TinyUSB from the AIOC project:
```
git clone https://github.com/skuep/AIOC && cd AIOC && git checkout 159895a && git submodule update --init --depth 1
cd <this repository>/aioc/fw
make AIOC=<path to AIOC>/stm32/aioc-fw          # receive only: PTT can never be asserted
make TX=1 AIOC=<path to AIOC>/stm32/aioc-fw     # adds transmit and PTT
make DIAG=1 AIOC=<path to AIOC>/stm32/aioc-fw   # USB info and RAM probe only
```
Needs `arm-none-eabi-gcc` and 32 KB of RAM on the chip (the diagnostic build fits 16 KB).

## Flash and restore
This replaces the stock AIOC firmware. Keep a copy of the official AIOC release image so you can go back.
```
dfu-util -d 1209:0001 -e                                            # reboot into the ST bootloader
dfu-util -d 0483:df11 -a 0 -s 0x08000000:leave -D build/modem_tx/fw.bin
```
If the first command does not work, short the BOOT0 pads on the AIOC board.

## USB ports
Two serial ports: `...-if00` takes modem commands, `...-if02` is a transparent pipe to the radio's serial port (38400 8N1 by default).

## Commands (one per line on if00)
| command | effect |
|---|---|
| `?`, `I`, `U` | help, information, status |
| `S` | self test on generated audio (nothing transmitted) |
| `L1` / `L0` | audio level meter on / off |
| `A<1-10>` / `A0` | stream the received audio to the host as hex text (16 kHz) |
| `B75`, `B150`, `B300`, `C0`, `C1` | baud rate, compensation |
| `R` | read the radio's signal strength |
| `K<call>` | set your callsign (required before anything is sent; kept in RAM only) |
| `D1` / `D0` | dry run on (default after every reset) / off: really transmit |
| `M<dst> <text>` | send an addressed message (callsign, `CQ` or `ALL`), up to 8 frames in one key-up |
| `N<dst> <text>` | the same without the end signature: a non-final burst of a longer message |
| `Q1` / `Q0`, `H<n>` | listen-before-talk on / off, busy threshold (raw signal strength) |
| `T<ms>`, `G<ms>`, `V<1-100>`, `X` | key-up lead, gap between frames, output level, abort |

Received frames print as `RX seq=.. ...: text`.

## Safety built in
- PTT pins are driven low at start-up; the receive-only build cannot assert PTT at all.
- A hardware-timed limit drops PTT after 12 s; it also drops on USB unplug, suspend or reset.
- Listen-before-talk is on by default and refuses to send if the radio gives no signal-strength reply.
- A command line that is too long is rejected, never silently cut short.

## Tools and tests
`tools/aioc_capture.py` records what the AIOC hears, `tools/decode_raw.c` decodes a recording offline, `tools/sdtmf_addr.py` is the reference
for the addressing convention, `tools/linktest.py` runs a two-station test over the air (**it transmits**), `tools/aioc_cmd.py <seconds> <command>...`
sends raw commands. `python3 tests/addr/compare_addr.py` and `sh tests/sdtmf/run.sh` (from this folder) check the C code on a PC.
