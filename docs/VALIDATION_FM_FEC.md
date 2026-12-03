# SDTMF Rev 0.5 reference modem: orthogonal-AFSK control, genie FEC estimate, equivalent FM audio channel, equal-peak drive sweep

Status: experimental, informative, simulation only. Not part of the standard. 2 December 2026. Code: `sim3.py`, `fm.py`, `fm_peak.py`, `fm_selftest.py`
(on top of `sdtmf05.py`, `sim2.py`). Raw data: `orth_1000.csv`, `fec_1000.csv`, `fm_200.csv`, `fm_peak_200.csv`. Earlier work: `VALIDATION_AWGN.md`.

## Caveats that apply to everything below
- Equivalent audio-channel model, NOT RF FM and NOT a measured transceiver. White/FM-shaped Gaussian noise only (no fading, no clock error, no dropouts: FM-4 to FM-7 not done).
- The blind receiver tries 8 start offsets and accepts any decode whose CRC passes. This is worth about 0.3-0.6 dB over one decode at the true offset (SDTMF-300 at 7.0 dB: 99.8% blind, 98.9% single). The AFSK receivers also try 8 offsets; whether the comparison is exactly fair is unverified.
- Frame-edge steps in the test buffer create spikes under differentiator-type pre-emphasis. fm_peak.py measures the peak in the frame interior; fm.py (FM1-FM3) was not corrected and its edge samples carry about 2% of the energy (about 0.1 dB effect). Any marginal result should be repeated with ramped edges.
- 200 trials per point (FM, drive sweep): zero failures bounds the frame-error rate at about 1.5% (95%). 1000 trials per point (orth, FEC).
- The 'SNR' definitions differ by experiment and are stated per section. Do not mix numbers across sections.

## 1. Orthogonal-tone AFSK control (SNR in 300-3000 Hz, equal power; sim2 method; 1000 trials)
| | 50% | 99% |
|---|---|---|
| SDTMF-300 | 4.7 | 6.5 |
| Bell 202 (1200/2200) | 7.2 | 9.0 |
| AFSK 1200/2400 (orthogonal) | 6.9 | 9.1 |
The advantage over AFSK (about 2.2-2.6 dB) is NOT explained by tone orthogonality. Consistent with, not proof of, the efficiency of 4-ary non-coherent orthogonal signalling.

## 2. Genie-aided bounded-distance RS estimate (300 baud and 75 baud; true timing known; random coded region; 1000 trials)
Success = last 4 acquisition + sync + header symbols all correct AND byte errors in the coded region (114 + 2t bytes) <= t. No RS decoder implemented; no erasures.
Byte errors per frame at 5.0 dB, SDTMF-300 (t=0 run): 0: 65.1%, 1: 28.3%, 2: 5.4%, 3: 1.2%. At -1.0 dB, SDTMF-75: 0: 60.2%, 1: 31.5%, 2: 6.9%, 3: 1.3%, 4: 0.1%.
SNR for 50% / 99% frames, 300 baud: t=0 4.7/7.1, t=1 4.2/5.8, t=2 3.8/5.9, t=4 3.4/5.7, t=8 3.0/5.8. 75 baud: t=0 -1.1/1.0, t=1 -1.7/-0.1, t=2 -2.0/-0.2, t=4 -2.0/-0.5, t=8 -2.0/-0.1.
The 99% point stops improving after t=1: header-region failure (not covered by payload FEC) is about 0.5% at 6.0 dB and 3% at 5.0 dB (300 baud).
Best goodput (chars/s, 300 baud): t=8 at 3.0-3.5 dB, t=4 at 4.0-4.5 dB, t=2 at 5.0 dB, t=1 at 5.5-6.5 dB, t=0 (no FEC) at 7.0 dB and above. Peak goodput costs: 147.4 (t=0) vs 145.5 (t=1) vs 143.3 (t=2). 75 baud: t=1 or 2 helps from -0.5 to 0.5 dB, t=0 from 1.0 dB.
Gain in the useful zone is about 1.3 dB (99%) to 1.7 dB (50%, t=8) for 1.5-12% overhead. These are ceilings for payload-only FEC with simple assumptions; header protection limits further gains.

## 3. Equivalent FM audio channel (fm.py; SNR defined after the limiter; 200 trials; "-" = not reached)
SNR (dB) for 50% / 99% frames:
| config | SDTMF-300 | Bell 202 | orth AFSK |
|---|---|---|---|
| AWGN control | 4.4 / 6.0 | 6.8 / 8.9 | 6.8 / 8.9 |
| FM-1 band 400-2700 | 4.8 / 6.9 | 7.0 / 8.9 | 7.4 / 9.0 |
| FM-1 band 500-2500 | 6.6 / 8.8 | 7.2 / 8.9 | 7.7 / 10.0 |
| FM-2 pre/de-emphasis, white noise (artificial stress) | 11.6 / 14.0 | 12.8 / 14.9 | 12.5 / 14.0 |
| FM-2 pre/de-emphasis, discriminator-shaped noise | 2.8 / 5.3 | 7.3 / 9.0 | 8.0 / 10.7 |
| FM-3 clip 2.0 x rms, shaped noise | 2.9 / 4.8 | 7.4 / 9.0 | 7.9 / 10.0 |
| FM-3 clip 1.5 x rms | 3.5 / 6.0 | 7.2 / 8.9 | 7.9 / 9.9 |
| FM-3 clip 1.0 x rms | 6.4 / 8.9 | 7.6 / 9.6 | 8.3 / 10.0 |
Filter attenuation at 450/750/.../2550 Hz: 300-3000: -0.2/0/0/0/0/-0.1/-0.4/-1.1 dB; 400-2700: -1.4/0/0/0/-0.1/-0.3/-0.9/-2.1; 500-2500: -5.2/-0.2/0/0/-0.2/-0.6/-1.6/-3.4.
Noiseless frames: all 24 combinations (3 modems x 8 configs) decoded 20/20. Complementary emphasis round-trips (gain 0.65 from rms restoration; residual 2.8% of rms).

## 4. Equal peak (limiter level L fixed; SNR_ref = (L^2/2)/noise; shaped noise; pre-emphasis; 200 trials)
Peak-to-rms of the waveforms: SDTMF-300 2.00, Bell 202 1.41. SNR_ref (dB) for 50% / 99% frames at drive d (d=1 linear, d>1 clipped; clipped-sample % and signal power relative to L^2/2 shown):
| mode | d=0.7 | d=1.0 | d=1.25 | d=1.5 | d=2.0 | d=2.5 |
|---|---|---|---|---|---|---|
| SDTMF-300 | 11.7/13.8 (0%, 0.14) | 8.7/10.8 (0%, 0.28) | 6.7/8.9 (0.8%, 0.43) | 5.4/7.0 (4.4%, 0.60) | 4.7/7.3 (18.7%, 0.92) | 5.5/8.7 (33.6%, 1.14) |
| Bell 202 | 12.3/14.5 (0%, 0.34) | 9.2/10.9 (0%, 0.68) | 7.7/9.8 (23%, 0.94) | 7.3/8.9 (33%, 1.10) | 6.7/8.5 (48%, 1.37) | 6.6/8.0 (62%, 1.52) |
| orth AFSK | 13.1/15.0 | 9.9/12.0 | 8.6/10.9 | 8.1/10.5 | 7.6/9.9 | 7.4/9.7 |
- Linear (d=1): SDTMF-300 needs 0.5 dB (50%) / 0.1 dB (99%) less SNR_ref than Bell 202 despite carrying 3.9 dB less average power; the pre-emphasis/shaped-noise model gives SDTMF extra margin.
- Best drive per modem: SDTMF-300 d=1.5 (99%: 7.0) to d=2.0 (50%: 4.7); Bell 202 keeps improving to d=2.5 (8.0/6.6) even at 62% of samples clipped; orth AFSK 9.7/7.4.
- At each modem's best drive, SDTMF-300 is ahead of Bell 202 by 1.9 dB (50%) / 1.0 dB (99%), ahead of orth AFSK by 2.7 / 2.7 dB.
- Spectral distortion / occupied bandwidth from clipping NOT measured. No clipping strategy should be adopted until it is.

## Not established
Real transceiver behaviour; performance with fading, clock error, dropouts, group-delay distortion; a coherent or otherwise better AFSK receiver; an actual RS code; whether the 500-2500 Hz narrow-band loss (the SDTMF advantage nearly vanishes there) can be recovered by preamble-assisted channel estimation (proposed, not tried).

## 5. FM-4 to FM-7 impairments (fm2.py, fm2_200.csv; 200 trials per point)
Baseline: pre/de-emphasis, discriminator-shaped noise, band 300-3000, no limiter. SNR is FIXED per modem, 1.5 dB above each modem's own 99% point (SDTMF-300 7.0, Bell 202 10.5, orthogonal AFSK 12.2 dB). This measures each modem's sensitivity to an impairment relative to its own threshold; it does NOT compare absolute performance at a common SNR. SNR is defined after any limiter and before tilt/dropout. Success % shown as "8-offset search with CRC accept / single decode at the true start offset (genie)". 200 trials: 0% or 100% means within about 1.5% of that value.
Receiver has no symbol-timing tracking after start-offset search.

| config | SDTMF-300 | Bell 202 | orth AFSK |
|---|---|---|---|
| baseline | 100 / 100 | 100 / 99.5 | 100 / 100 |
| FM-4 clock +/-50 ppm | 100 / 100 | 100 / 100 | 100 / 100 |
| +100 ppm | 100 / 100 | 100 / 98.5 | 100 / 100 |
| +/-200 ppm | 100 / 100 | 100 / 95-96 | 100 / 100 |
| +500 ppm | 100 / 100 | 91 / 0 | 100 / 0 |
| +/-1000 ppm | 100 / 16-17.5 | 0 / 0 | 0 / 0 |
| +2000 ppm | 18 / 0 | 0 / 0 | 0 / 0 |
| FM-5 tilt, high tones attenuated 3 / 6 / 9 / 12 dB | 98.5 / 22 / 0 / 0 | 84 / 0.5 / 0 / 0 | 95 / 0.5 / 0 / 0 |
| tilt, low tones attenuated 3 / 6 / 9 / 12 dB | 98 / 6.5 / 0 / 0 | 99 / 76 / 5 / 0 | 100 / 92.5 / 27 / 0 |
| FM-6 dropout 1 / 2 / 5 / 10 / 20 ms | 91 / 64 / 6.5 / 4 / 2 | 68 / 33.5 / 7.5 / 3.5 / 2 | 69 / 44 / 6.5 / 2.5 / 2.5 |
| noise burst (+10 dB) 2 / 5 / 10 ms | 91.5 / 68 / 44.5 | 81.5 / 55.5 / 31.5 | 93 / 68 / 44 |
| FM-7 A (100 ppm, 3 dB tilt, 400-2700 Hz, 2 ms dropout) | 52 | 22.5 | 23.5 |
| FM-7 B (100 ppm, 6 dB tilt, 500-2500 Hz, 5 ms dropout, 5 ms burst) | 0 | 0 | 0 |
| FM-7 C (100 ppm, 3 dB tilt, clip 2.0, 2 ms dropout) | 58 | 15 | 35.5 |

Observations
- Clock error: with the 8-offset search, SDTMF-300 tolerates at least +/-1000 ppm over the 260-symbol frame without timing tracking; both AFSK variants fail by 1000 ppm and degrade from about 500 ppm. Drift in symbols is ppm x frame symbols (0.026 symbol at 100 ppm), so this holds at 75, 150 and 300 baud. Typical crystal mismatch (tens of ppm) is far inside this. Single-decode results are far worse at large offsets, so the multi-offset search is doing real work.
- Tone imbalance: SDTMF-300 is the most sensitive to attenuation of the low tones (6 dB tilt with low tones attenuated: 6.5%, against 76% and 92.5% for AFSK) because 450 Hz carries the largest attenuation and the 4-way decision spreads over more tone levels. It does best when the high tones are attenuated. Real radios roll off at low audio frequencies, so this is a practical weakness. Preamble-assisted channel estimation (proposed) addresses it; not tried.
- Dropouts: no uncoded frame survives 5 ms or longer for any modem. SDTMF-300 is the most tolerant of short dropouts (1 ms: 91% vs 68-69%) and of noise bursts.
- Combined: SDTMF-300 stays ahead of both AFSK variants in the milder combined cases (A, C) and all fail in B.
- No FEC applied anywhere in this section. Geometric burst limits: 5 ms dropout affects at most 3 symbols (2 bytes) at 300 baud; whether RS (with or without erasures) recovers these has not been tested.

## 6. Preamble-assisted channel compensation (comp.py; comp_fixed_200.csv, comp_sweep_100.csv) - SDTMF-300 only, transmitted signal unchanged
Receivers (all blind, 8 start offsets, CRC accept, fixed symbol grid): A existing; B linear dB-vs-frequency fit to the 20 known preamble symbols; Bq quadratic fit; C per-tone estimate with 750 Hz interpolated; O oracle (true gains from the noiseless frame; not realisable). B/Bq/C use a Rician-likelihood detector with pooled noise energy from the unexpected tones and gains clamped at -15 dB. Channel as FM-5/FM-2 (pre-emphasis, discriminator-shaped noise); SNR defined before the tilt, so a tilt removes signal but not noise. Preamble location by a gain-independent score; acquisition succeeded in 100% of all 200-trial runs.
Fixed 7.0 dB, 200 trials (% frames): low tones -6 dB: A 8, B 20, Bq 20.5, C 16.5, O 24; high tones -6 dB: A 28, B 42.5, Bq 40, C 26, O 44; band 500-2500: A 97.5, B 99.5, Bq 100, C 99.5, O 100; 6 dB tilt + 500-2500: A 6, B 16.5, Bq 13.5, C 15.5, O 25; +-3 dB tilt and band 400-2700: all 98-100; +-9/12 dB: all 0.
SNR for 50% / 99% (100 trials per point, interpolated):
| config | A | B | Bq | C | O |
|---|---|---|---|---|---|
| baseline | 3.2/5.0 | 3.1/5.5 | 3.2/5.0 | 3.4/5.8 | 3.1/5.0 |
| low tones -6 dB | 8.1/10.5 | 7.6/9.9 | 7.6/9.8 | 8.0/10.0 | 7.5/9.5 |
| band 500-2500 | 5.3/7.8 | 5.1/7.0 | 4.0/6.7 | 4.4/7.0 | 3.5/6.0 |
Findings: (1) compensation recovers 0.5-1.3 dB (99%), about 0.5-0.6 dB of the 1.0 dB available to the oracle at 6 dB low-tone tilt, and 1.1 dB of 1.8 at the narrow band; (2) smooth fits (B, Bq) beat per-tone estimates (C), whose 1-3 observations per tone are too noisy; C slightly hurts the undistorted channel (5.8 vs 5.0 dB at 99%); (3) the oracle itself costs 4.5 dB at 99% for 6 dB low-tone tilt (9.5 vs 5.0), i.e. the loss is real SNR lost at the attenuated tone, not detector bias; no receiver processing can recover it; (4) acquisition is not the bottleneck, so no change to the acquisition sequence is supported.
Caveat on section 5: its tilt ran linearly across 450-2550 Hz, so SDTMF saw the full tilt across its extreme tones while the AFSK tones (1200/2200/2400) saw about half. Section 5 tilt numbers are not like-for-like; compare at equal attenuation of the actual tones before drawing a modem-vs-modem conclusion. Not repeated for AFSK yet.
Not tested: slow/real filter shapes (non-monotone, group delay), dropouts with compensation, hardware audio.

## 7. Matched differential tilt and B vs Bq (tilt_match.py; tilt_match_200.csv, bq_400.csv)
Tilt here spans each modem's OWN tone span (SDTMF 450-2550, Bell 202 1200-2200, orthogonal AFSK 1200-2400); D dB between its lowest and highest tone; the LEAST attenuated tone is at 0 dB; SNR defined before the tilt; fixed SNR per modem as in section 5 (7.0 / 10.5 / 12.2 dB, each 1.5 dB over its own 99% point, so absolute SNR differs). AFSK receivers unchanged; SDTMF shown as A / Bq. 200 trials, % frames decoded:
| D (dB) | 0 | 1.5 | 3 | 4.5 | 6 | 8 |
|---|---|---|---|---|---|---|
| SDTMF low tones attenuated | 100/100 | 99/100 | 97/98 | 66/83 | 7/28 | 0/0 |
| Bell 202 low | 100 | 100 | 98 | 66 | 15 | 0 |
| orth AFSK low | 100 | 100 | 99 | 81 | 19 | 0 |
| SDTMF high tones attenuated | 100/100 | 100/100 | 97/99 | 82/90 | 30/37 | 0/1 |
| Bell 202 high | 100 | 98 | 79 | 10 | 0 | 0 |
| orth AFSK high | 100 | 99 | 91 | 32 | 1 | 0 |
At equal differential attenuation the existing SDTMF receiver is comparable to AFSK for attenuated low tones (66 vs 66/81 at 4.5 dB) and clearly better for attenuated high tones; with Bq it is ahead in both directions at 4.5 dB. Section 5's conclusion that SDTMF is the most tilt-sensitive modem is retracted: it came from SDTMF's wider span, not from a less tolerant detector. Both comparisons are valid for what they measure (same audio channel vs same imbalance); absolute SNR differs per modem, so this is sensitivity relative to each modem's own threshold.
B vs Bq, 400 trials paired (frames only one decodes: B-only/Bq-only): narrow band 500-2500 at 5.0 dB: 9/156 (A 123, B 199, Bq 346 of 400); at 6.0 dB: 1/41; linear tilts: low 6 dB at 8/9 dB 22/32 and 6/9, high 6 dB at 8 dB 25/20; baseline 4.0 dB 16/9, 5.0 dB 1/2. Bq is clearly better on the band-limited (non-linear) response and indistinguishable from B on linear tilt and baseline (differences within sampling noise). Bq selected as the experimental compensated receiver; B kept as a simpler fallback.

## 8. Real Reed-Solomon in the SDTMF-300 frame (rsfec.py, rs256.py; rs_awgn_300.csv, rs_burst_300.csv; 300 trials per point)
Frame: t=1 = 2 parity bytes (264 symbols), t=2 = 4 parity bytes (268 symbols); t=0 = Rev 0.5 (260). Receivers A and Bq, 8-offset search, CRC-16 accept (CRC inside the codeword, checked after correction). Erasure policy (naive): erase the lowest-margin bytes below thr, at most 2t; thr 2.0 and 4.0 gave identical results. Success = decoded text equals transmitted text.
White noise in 300-3000 Hz, no emphasis, SNR 50% / 99% (A; Bq within 0.1-0.2 dB): t=0 4.6/6.9; t=1 errors-only 4.1/5.9; t=2 errors-only 3.7/5.7. Genie estimate (sec 2, different noise realisation, true timing): t=1 4.2/5.8, t=2 3.8/5.9. Real decoder reproduces the genie estimate within sampling error; gain at 99% about 1.0 dB (t=1) and 1.2 dB (t=2).
Erasure marking in white noise: HARMFUL with this policy (t=2 at 4 dB: 67% errors-only vs 43% with erasures). Marking s bytes costs s of the 2t budget and a further unmarked error costs 2, so t=1 can then correct nothing else. A decoder should try errors-only first and use erasures as a second attempt; not tested.
Bq vs A with FEC in white noise: no difference (flat channel). Bq + FEC on a band-limited channel NOT tested.
Dropouts and bursts, FM-2 channel at 8.5 dB, % frames ok (t=0 / t=1 errors-only / t=1 erasures / t=2): drop 1 ms 94/100/100/100; 2 ms 67/97/97/97; 3 ms 40/97/97/96; 5 ms 13/82/93/94; noise burst +10 dB 2 ms 97/100/100/100, 5 ms 86/99/99/99.
- 2 parity bytes recover dropouts up to 3 ms without erasures; at 5 ms erasures lift t=1 from 82% to 93%; 4 parity bytes give 94% without erasures.
- The residual 6-7% at 5 ms is consistent with the dropout landing on the preamble/header (about 20-22 of 264 symbols are not protected by RS) - NOT verified by a per-region diagnostic. If confirmed, header protection is what limits burst tolerance.
- Not measured: how often RS miscorrects (decoder returns a wrong word) and the CRC rejects it; wrongly accepted frames; goodput; header failure rate by region.

## 9. Staged decoding, failure classification, miscorrection count (rsfec2.py; rs2_400.csv; 400 trials per point, receiver A, SDTMF-300)
Staged = errors-only first, then erasures (lowest-margin bytes with margin < 2.0, at most 2t) if that fails; CRC-16 governs acceptance. % frames ok, errors-only -> staged:
white noise 4 dB: t=1 42.8 -> 45.0, t=2 64.8 -> 66.5; 5 dB: t=1 93.5 -> 95.0, t=2 97.0 -> 97.2; dropout 3 ms: 95.8 -> 95.8 (t=1), 95.0 (t=2) both; dropout 5 ms: t=1 81.8 -> 90.5, t=2 91.5 -> 91.5; dropout 10 ms: t=1 25.5 -> 88.8, t=2 91.8 -> 92.0; burst 5 ms: 99/98 unchanged. Staged was never worse than errors-only and removes the white-noise penalty seen in sec 8 (single-stage erasure policy).
Failure classification (failed frames are 'no valid header' = acquisition/sync pattern or header CRC-8 failed at every start offset, vs 'header ok, payload lost'), staged: dropout 5 ms t=1: 35 no-header / 3 header-ok of 400 (failures 9.5%); t=2: 32 / 2; dropout 10 ms t=2: 32 / 0; dropout 3 ms: 13-19 / 1-4; burst 5 ms: 4-8 / 0; white noise 5 dB t=2: 10 / 1, 4 dB t=2: 40 / 94. => essentially every residual dropout/burst failure with 2t>=2 parity is a lost preamble-sync-header region, not payload. Not separated: sync pattern (8 symbols compared exactly) vs header+CRC-8 (12 symbols); by symbol count about 40% / 60%. RS(8,6) on the header would address only the header part, and corrects one byte error or two erasures, so a 5 ms dropout (2-3 symbols, possibly 2 bytes) would often exceed it without erasures.
Integrity: about 5200 RS decodes returned a word that the CRC-16 then rejected (counted over all 8 start offsets and both stages, so includes decodes at wrong offsets and is not a per-frame rate); wrongly accepted frames: 0.
