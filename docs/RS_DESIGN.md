# SDTMF experimental Reed-Solomon payload FEC - design (experimental, NOT part of Rev 0.5). 2 December 2026
Code: `rs256.py` (reference, pure Python, `python3 rs256.py selftest` passes).

## Decisions
- Field GF(256), x^8+x^4+x^3+x^2+1 (0x11D), alpha = 2. One codeword byte = two SDTMF symbols (high nibble first, as everywhere else).
- Generator g(x) = prod_{i=0}^{2t-1} (x - alpha^i). Parity = remainder of m(x)x^(2t) mod g(x). Parity bytes follow the message.
- Message protected = payload (M bytes) || CRC-16 (2 bytes). The header is NOT inside the code (header protection is a separate question).
  Codeword = M + 2 + 2t bytes <= 255 (max 128 chars -> M <= 112, so n <= 118 + 2t-2: no real shortening constraint).
  Frame symbols: S(M,t) = 32 + 2(M + 2 + 2t) = 36 + 2M + 4t. 128-char packed ASCII: t=1 -> 264 symbols (+1.5%), t=2 -> 268 (+3.1%).
- CRC-16 is computed over header(5 bytes) || payload exactly as Rev 0.5 and is carried inside the codeword. After RS correction the receiver
  recomputes the CRC-16; the frame is accepted only if it matches. This is essential: beyond the correction bound the decoder miscorrects
  (measured, 114-byte message, t+1 byte errors: 45% miscorrected for 2 parity bytes, 10% for 4) and only the CRC rejects these.
- Strengths evaluated: t=1 (2 parity bytes) and t=2 (4 parity bytes). Rule 2e + s <= 2t (errors e, erasures s).
- Decoder: syndromes, Berlekamp-Massey initialised with the erasure locator, Chien search, Forney (fcr=0), final syndrome check.
- FEC nibble values are NOT assigned. For experiments only: 1 -> 2 parity bytes, 2 -> 4 parity bytes (profile F remains experimental).
## Verification done
- Parity for the ISO/IEC 18004 (QR) version 1-M "HELLO WORLD" block (same field, fcr 0, 10 parity bytes) matches the published values: external vector.
- Random tests: 300 trials each for t in {1,2,4}, k in {1,2,14,114,128}: all patterns with 2e+s <= 2t corrected (erased bytes arbitrary).
- Beyond-bound behaviour measured (see above). Decoder never raises on bad input; returns None.
## Not done
- Not integrated into the modem frame; erasure marking from tone-energy margins not designed/tested; no performance numbers yet (genie estimate in VALIDATION_FM_FEC.md sec 2 is the reference to compare against);
  no independent RS library was available to cross-check beyond the QR vector (reedsolo/galois not installed).
