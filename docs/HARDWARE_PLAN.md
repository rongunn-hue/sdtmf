# Hardware plan: STM32F407 with an AIOC and a radio

Status: plan only. The modem core and a host-fed test run on the STM32F407 board. The USB host code, audio path to the AIOC, PTT and any radio
test are not built. Figures below come from datasheets and project documentation, not from measurements on this board, unless stated.

## Signal path
```
radio (2 m FM)  <->  AIOC (USB sound card + serial port)  <->  STM32F407 (USB host)
```
The final device is the STM32 alone with the AIOC and the radio. A PC is only a test bench.

## The AIOC (All-In-One-Cable)
- USB-C adapter that appears as a mono 48 kHz sound card (one capture channel, one playback channel), a CDC serial port, and a CM108-style HID
  interface (HID PTT needs firmware 1.2.0 or later).
- PTT through the serial port: keyed = DTR high and RTS low; unkeyed = DTR low or RTS high. The device must be left unkeyed (DTR low, RTS high) at start.
- The 48 kHz rate gives a whole number of samples per symbol at every SDTMF rate: 640, 320 and 160 samples at 75, 150 and 300 baud.
- Its real USB descriptors have not been inspected yet. Read-only `lsusb -v` on a PC will show the exact audio formats and endpoints.

## Consequence: the STM32 must be the USB host
It has to enumerate the AIOC, set up isochronous audio in both directions, and drive PTT over the serial interface. This is the main remaining
work; the modem itself is small. USB bandwidth is not a concern: 16-bit mono 48 kHz is 96,000 bytes/s each way, about 12.8% of full-speed signalling.

## STM32F407 USB hardware (datasheet DS8626)
| | OTG_FS | OTG_HS (internal full-speed PHY) |
|---|---|---|
| Pins | PA11 DM, PA12 DP, PA10 ID, PA9 VBUS | PB14 DM, PB15 DP, PB12 ID, PB13 VBUS |
| Host channels | 8 | 12 |
| FIFO | 1.25 KB | about 4 KB |
| DMA | none | internal USB DMA |
| Currently used for | serial link in device mode | unused |
- Host mode needs a 5 V source for bus-powered devices; the chip does not supply VBUS. A self-powered USB hub is one way to supply the AIOC.
- Options: (1) OTG_HS in full-speed mode on PB14/PB15 with an added USB connector, keeping the existing port for a PC link; (2) the existing
  micro-USB port with an OTG adapter, which gives up the PC serial link.
- With the USB port used as host, debug output moves to a USART on header pins with a USB-serial adapter (through a level shifter if it is 5 V).

## Software candidates
- TinyUSB (MIT): `audio_host` class (isochronous capture and playback, UAC1 and UAC2), DWC2 host controller driver, CDC host class. Not yet tried:
  composite CDC-plus-audio handling, hub behaviour and isochronous through a hub.
- Linux `dwc2` and `snd-usb-audio` drivers are useful as references only (GPL).

## Memory (current test build)
About 50 KB of flash for receive plus transmit plus the test commands. The receiver needs about 21 KB of RAM. The chip has 128 KB of main RAM
plus 64 KB of CPU-only RAM (CCM) that DMA and USB cannot reach. Buffers filled by USB or DMA must stay in the main RAM.

## Open items
- Inspect the AIOC descriptors.
- Choose the USB port and the power arrangement (hub or switch).
- Build and try the TinyUSB audio host and CDC host on this chip.
- Measure the extra CPU load of USB audio; the receiver's busiest block currently uses about 68% of its time window.
- Radio tests, only with explicit authorisation. No transmitter is keyed by any code in this repository.
