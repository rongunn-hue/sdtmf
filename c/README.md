# SDTMF modem core (experimental), portable C

`src/sdtmf.c` and `src/sdtmf.h`: no malloc, no OS, float32, 48 kHz audio.

Contents:
- CRC-8 and CRC-16, packed 7-bit text.
- GF(256) Reed-Solomon with errors and erasures (experimental, not in the standard).
- Framer: Rev 0.5 framing plus experimental RS profiles 1 and 2 (2 and 4 parity bytes).
- Streaming transmit tone generator (continuous phase).
- Buffered reference receiver: 8 start offsets, optional quadratic preamble compensation ("Bq"), staged errors-only then erasure RS decode, CRC-16 acceptance.
- Streaming receiver (`sdtmf_stream_*`): takes samples in any block size, about 21 KB of RAM, no sample history, re-acquires timing on every frame.

Test (host, ASan and UBSan): `sh c/tests/run.sh` from the repository root. It needs Python 3 with numpy and scipy, and gcc. It checks
CRCs, packing, an external Reed-Solomon vector, 1,600 random RS cases, frame generation and the modulator against the Python reference, and
decoding of 96 noisy files against the Python outcomes. It also decodes back-to-back frames with odd gaps at all three rates and checks that
noise alone gives no false frames.

Build size on ARM (Cortex-M4F, -Os): about 8 KB of code and 21 KB of RAM. Double precision is used only in the once-per-frame channel fit.

Not done: audio I/O (ADC/DAC or USB audio from an AIOC), PTT, any radio. The code only produces and consumes samples. It never keys a transmitter.
