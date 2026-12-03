# STM32F407 test application

`sdtmfrx.c` is a test program for an STM32F407VET6 board, built on the shared board support code (`board.c`, `board.h`, USB CDC serial,
SDIO driver helpers) which is NOT included here, together with `../c/src/sdtmf.c`. It is not a complete firmware.

Commands (sent over the USB serial port as byte 0x01 followed by the letter):
| Key | Action |
|---|---|
| `R` | Receive: 48 kHz 16-bit samples sent by `tools/sdtmfsend.py` are decoded with the streaming receiver; the text is written as a new file on a FAT32 card whose volume label is SANDBOX |
| `T` | Transmit-to-host: read a text file from the card, encode it, and stream the audio back over USB serial at real time; `tools/sdtmfrec.py` records it to a WAV and decodes it |
| `W` | Write a file received over serial to the card (same safety rules) |
| `i`, `z`, `s` | card initialisation and read tests |

Safety rules in the code: the card is written only if its volume label is SANDBOX, existing files are never overwritten, every written sector is read
back and compared, and working data lives in RAM (flash is not written at run time). No radio output and no PTT exist in this program; audio only
goes to the USB serial link.

Host tools (Python 3, numpy; they use the reference modem in `../python/`):
- `tools/sdtmfsend.py <file.wav> [NAME.EXT] [baud] [comp] [rt]` feeds a WAV to the board (`rt` paces it at real time).
- `tools/sdtmfrec.py <out.wav> <out.txt> [CARDNAME.EXT] [baud] [fec] [pace_us]` records the board's transmit audio and decodes it.
  The USB output pace must be at least 144 microseconds per packet (500 is used by default); a pace of 0 stalls the board's USB output.
The serial device path in the tools is set near the top of each file and must match the board.

Results of the host-fed tests (Revelation 1 text, 24 frames, 300 baud): receive 24 of 24 frames with an identical text checksum; about 18% average
and 68% peak CPU use on the Cortex-M4F at real-time pace; transmit-to-host decoded 24 of 24 by the Python reference.
