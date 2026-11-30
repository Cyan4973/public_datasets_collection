# imec-IDLab UWB TDoA Racks DW1000 CIR int16 development

## Outcome

Accepted `imec_uwb_tdoa_racks_dw1000_cir_i16`: raw ultra-wideband channel impulse responses (CIRs) from the Qorvo DW1000 receivers (Wi-PoS anchors) of the imec-IDLab / Ghent University Industrial IoT Lab. The data is the "Racks" NLOS run, emitted one sample per TDoA superframe.

This is the corpus's first radio channel impulse response in the time domain. Nearby material already in the corpus:
- int8 ESP32 Wi-Fi CSI, which is frequency domain;
- complex-int16 SigMF IQ recordings;
- acoustic room impulse responses.

The novelty kind is therefore new_quantity, not new_modality.

## Source and rights

- Dataset card: Hugging Face `iwine-ugent/uwb-positioning-datasets`, pinned at revision `d813ce72783241142102723b77c09c0f5fa165d1`.
  - README is 26,862 B, sha256 `bb3c27062843cef9278f692b96c4b389e3eb9233674f95a17e332f46385428cd`.
  - The live card is byte-identical on 2026-11-30.
- License: Apache-2.0.
  - The front matter says `license: apache-2.0`.
  - The card says: "This repository offers multiple open source UWB Positioning Datasets, collected in two imec-IDLab, Ghent University testbeds".
  - Its table row `| Racks | 15 | 15505 | NLOS | [Download](https://cloud.ilabt.imec.be/index.php/s/7FpmH2WqGNYdjcE) |` links the exact share.
  - There is no gating or extra-terms prompt. The Nextcloud share itself has no license file.
  - Citation: Coppens, Shahid, De Poorter, arXiv:2507.03523 (2025).
- Data file: `processed.csv` from the public share `7FpmH2WqGNYdjcE`, fetched anonymously over WebDAV with the `X-Requested-With: XMLHttpRequest` header.
  - 254,771,020 B, etag `c476647a9a6937c10c4823016d44b5b5`, last modified 2023-11-30.
  - sha256 `33b46be3893b81ea555d8c695d4318acd685e6806b00b36ff8385c78677b9293`. The share publishes no checksum, so this was recorded on the first download and is now pinned.

## Shape and conversion

- The natural record is one TDoA superframe: a single tag transmission as logged by every anchor that received it.
  - The card defines it this way: "a superframe indicates one transmission by the tag (received by multiple anchors) ... data at multiple anchors from the same transmission can be combined".
  - The card's `#samples` for Racks (15,505) counts superframes, not the 100,557 CSV rows.
  - The share publishes an `anchors_per_superframe.png` plot.
- A sample has shape `[n_anchors, 300, 2]` int16, little-endian, C order (anchor, tap, re/im), with anchors in ascending numeric id.
- Each `cir` must be exactly 2,400 hex characters. `bytes.fromhex` gives 1,200 bytes = 600 LE int16, which are written unchanged: no scaling, rxpacc normalisation, magnitude or re-windowing.
- PHY check: tag 0, channel 5, 110 kbps, tx_power 30, constant on all 100,557 rows.
- 324 rows (0.32%) with truncated hex are dropped.
- Superframes heard by a single anchor (5,391 of 20,898 ids; 5.4% of CIRs) are dropped, not padded, because they carry no TDoA pair. The remaining count, 15,507, matches the card's 15,505.
- `anchor`, `rxpacc` and `fp_index` go into one auxiliary int32 table `[superframe, anchor_id, rxpacc, fp_index_milli]`.
- Scope: the Racks run only. The LOS Tour/Random/Grid runs, Racks 2 and the TWR datasets are excluded for homogeneity.

## Accepted output

- Data rows: 100,557. CIRs kept: 94,842.
- Primary samples: 15,507 superframes.
- Primary values: 56,905,200. Primary bytes: 113,810,400.
- Sample size: minimum 1,200 values (2 anchors), median 4,200 (7 anchors), maximum 7,200 (12 anchors).
- Anchors per sample: 2:1717, 3:1509, 4:1139, 5:1209, 6:1837, 7:2979, 8:2629, 9:1705, 10:607, 11:154, 12:22.
- Auxiliary: one int32 table of 1,517,472 B.
- zlsim: verdict OK. The nearest family is `fsdd_pcm16` at feature distance 0.0549, compression loss 0.0276.

## Judge checks

- `gate.py` PASS, no warnings. I ran `verify.sh` myself and it passed in 13 s with all counts above reproduced. `build.sh` reads only the local CSV after a sha256 check.
- Byte provenance: I decoded superframes 59, 60 and 1000 directly from the CSV. Each anchor's block appears at offset `k*1200` of the sample file, in ascending anchor order.
- Value semantics:
  - The little-endian noise floor is confirmed: 47% of |x|<100, and the pre-cursor std has a median of 67.
  - The first path is at taps 90-109 in 96% of CIRs, followed by a multipath tail.
  - The global range is -16,511..16,509. 19.3% of CIRs have 1-2 peak taps at the DW1000 accumulator ceiling (about ±16.45k) with no flat-topped clipping; this is native device behaviour.
  - Per-sample modal fraction is about 0.5%. All 94,842 CIR blocks are distinct, and 0 of 82,131 consecutive same-anchor pairs are more than 50% identical.
- Grouping coherence:
  - Wrap-aware DW1000 ts spread within a superframe, excluding anchor 0x9BD8: median 2,701 ticks, p90 4,247.
  - 0x9BD8 carries a variable offset, median about 8e6 ticks, so the README's "constant offset" wording is approximate.
  - 200 groups (1.3%) show one anchor with a constant ~4.0e11-tick timebase offset over consecutive ids. That is a clock offset, not mis-grouping.
  - 1,218 of the 1,264 groups with more than 0.5 s host-Logtime spread are ts-tight, so the spread is backhaul latency.
  - 0 of 5,391 single-anchor rows ts-match a nearby multi-anchor superframe, which confirms they are separate blinks.
- Rights: I read the pinned card and re-fetched the live card (identical sha256). I confirmed the license line and the Racks row linking the exact share token, and ran a PROPFIND on the share, which still lists `processed.csv`. No credentials, no personal data.
- Novelty: `novelty.py` with the URLs and the terms uwb/dw1000/channel impulse/tdoa/qorvo/iwine/ilabt found only self matches. Type, instrument and archive keys have 0 hits. The vocabulary has no radio CIR family.
