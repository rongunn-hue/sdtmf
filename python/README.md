# SDTMF Python encoder and decoder (Linux)

Offline tools for the SDTMF Rev 0.5 baseline profile: text to a WAV file, and a WAV file back to text.
They read and write files only. They do not open an audio device, do not touch a radio, and do not transmit anything.

## Files
| File | Purpose |
|---|---|
| `sdtmf_encode.py` | text to WAV |
| `sdtmf_decode.py` | WAV to text |
| `sdtmf05.py` | the reference modem both tools use (CRCs, 7-bit packing, framer, modulator, demodulator, parser, `selftest`) |

## Requirements
- Python 3 and `numpy` (`pip install numpy` if missing). Nothing else.
- Run the scripts from any directory. They find `sdtmf05.py` next to themselves.

## Encode: text to WAV
```
python3 sdtmf_encode.py  (-f TEXTFILE | -t "TEXT" | -)  -o OUT.wav  [-b 75|150|300]  [--gap S]  [--lead S]  [--tail S]  [--force]
```
| Option | Meaning |
|---|---|
| `-f FILE` | read the text from FILE |
| `-t "TEXT"` | use the text given on the command line |
| `-` | read the text from standard input |
| `-o OUT.wav` | output file. An existing file is never overwritten unless `--force` is given |
| `-b BAUD` | 75, 150 or 300 baud (default 300) |
| `--gap S` | seconds of silence between frames (default 0; frames may follow each other with no gap) |
| `--lead S` / `--tail S` | silence before the first and after the last frame (defaults 0.5 s and 0.2 s) |

Examples:
```
python3 sdtmf_encode.py -t "CQ CQ de TEST" -o hello.wav
python3 sdtmf_encode.py -f chapter.txt -o chapter.wav -b 300
echo "short note" | python3 sdtmf_encode.py - -o note.wav -b 75
```
What it does to the text:
- Curly quotes and dashes become plain ASCII (`'`, `"`, `-`). Any other non-ASCII character is an error.
- Line breaks (Unix LF) are sent as ordinary characters; CRLF and CR become LF. Tabs and runs of spaces become one space.
- The text is cut into frames of exactly 128 characters (the last one shorter), numbered 0, 1, 2 and so on (the number wraps at 256). A word may be split across frames; the decoder simply joins the frames.
- Each frame is packed to 7 bits per character when that is shorter than plain ASCII.

Output is a 48 kHz, mono, 16-bit WAV with the peak at 80% of full scale. 300 baud is about 1200 bit/s, so a full 128-character frame takes
about 0.87 s. A 3,000-character text takes about 20 s.

## Decode: WAV to text
```
python3 sdtmf_decode.py  IN.wav  [-b auto|75|150|300]  [-o OUT.txt]  [-v]  [--force]
```
| Option | Meaning |
|---|---|
| `IN.wav` | 48 kHz, 16-bit WAV. Stereo files use the first channel |
| `-b BAUD` | 75, 150, 300, or `auto` (default): try all three and keep the one that decodes the most frames |
| `-o OUT.txt` | write the text to a file (never overwritten unless `--force`); without it the text is printed |
| `-v` | list each frame found (sequence number, length, start offset) |

Examples:
```
python3 sdtmf_decode.py hello.wav
python3 sdtmf_decode.py chapter.wav -o chapter_decoded.txt -v
python3 sdtmf_decode.py recording.wav -b 150
```
The summary line (frames, baud, characters) goes to standard error, so the text on standard output can be piped or redirected cleanly.
The exit status is 1 if no frame could be decoded.

How it works, briefly: the signal is cut into symbol-length windows at 8 different start offsets. In each window the strongest of the four low
tones and the strongest of the four high tones give a 4-bit symbol. The sync pattern is searched for, and a frame is accepted only if both its
header CRC-8 and its payload CRC-16 pass. Frames found at any offset are merged, put in sequence order and de-duplicated.

## Round trip check
```
python3 sdtmf_encode.py -t "The quick brown fox." -o /tmp/t.wav
python3 sdtmf_decode.py /tmp/t.wav
```
prints `The quick brown fox.` Audio made by the C encoder on the STM32 board decodes the same way.

## Limits
- Baseline profile only: no Reed-Solomon error repair and no channel compensation. Those exist in this folder (`rs256.py`, `comp.py`,
  `rsfec.py`) and in the C code (`../c/`), but are not part of Rev 0.5.
- The decoder is a plain strongest-tone receiver, so it needs a reasonably clean recording. It has no handling for severe noise, dropouts or
  tilted or band-limited audio beyond the CRC checks.
- More than 256 frames in one file (about 32,000 characters) is not supported by the decoder's sequence ordering.
- The tools work on files. They do not record from or play to a sound card.
