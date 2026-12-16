# PhysioNet healthy-subject Holter RR intervals uint16: development report

## Outcome

I accepted `physionet_rr_healthy_holter_intervals_u16`. It holds the complete 24-h beat-to-beat RR interval series of every distinct subject in PhysioNet's *RR interval time series from healthy subjects* v1.0.0 (Irurzun, Garavaglia, Defeo & Thomas Mailland, 2021). The values are stored unchanged as native little-endian `uint16` milliseconds.

This is the first per-beat cardiac interval family in the local and downstream corpus. The nearest families are different quantities:
- `physionet_ctu_uhb_ctg_fhr_u16`: fetal heart *rate* resampled at 4 Hz, in bpm×100 codes.
- `zenodo_mturk_fitbit_heartrate_u8`: wearable bpm.
- the ECG waveform families: raw biopotential.

Strict v2 rates it STRONG: production-model gap -14.04%, nearest family `tr_train:eq_mag` at fdist 0.28, not a clone.

## Source and rights

- Project page: https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/ (version DOI 10.13026/51yd-d219, published 2021-08-30).
- Files come from PhysioNet's anonymous open S3 mirror `https://physionet-open.s3.amazonaws.com/rr-interval-healthy-subjects/1.0.0/`.
- `SHA256SUMS.txt` is pinned (sha256 `569d6d3e…0e745e`, 11,000 bytes, 149 entries) and transitively pins all 147 subject files (92,185,383 bytes) and `LICENSE.txt`.
- License: CC BY 4.0. The project page's Access Policy says: "Anyone can access the files, as long as they conform to the terms of the specified license. License Creative Commons Attribution 4.0 International Public License". The release ships the CC BY 4.0 legal code as `LICENSE.txt`. `download.sh` re-checks both the page and the license file on every run.
- The data are de-identified health data from healthy volunteers (ethics approval and written consent per the authors), with files named by numeric ID only. `patient-info.csv` is not downloaded and no demographic field is emitted.

## Shape and conversion

Each natural record is one subject's `<ID>.txt`: one positive decimal RR interval in ms per line. Each record becomes one sample, in numeric subject-ID order (000-013, 401-427, 4000-4120 with gaps).

- **Parsing:** tokens must match `[1-9][0-9]*` and be at most 65535. Anything else is fatal; nothing is clipped, resampled, rescaled or filtered.
- **Encoding:** values are written in file order as `<H`.
- **Source quirk 1:** `008.txt` ends with a lone `@` line. Both parsers drop it, only in that file and only as its final line.
- **Source quirk 2:** `404.txt` is published as a byte-identical copy of `403.txt` (same sha256 `ac2c7974…3f400` in the official checksum list). It yields no sample. Build and verify both require it to stay an exact copy, and any other duplicate is fatal.
- **Artifact removal:** the source removed artifact segments (at most 8% of a record, none longer than 20 s) and concatenated the RR values on either side. This is documented, kept as published, and no gap markers are inserted.

## Accepted output

| | |
|---|---|
| Source subject files | 147 (92,185,383 bytes) |
| Primary samples | 146 |
| Primary values | 22,494,691 |
| Primary bytes | 44,989,382 |
| Values per sample | min 35,925; median 166,104 (lower) / 166,943.5 (gate); max 226,787 |
| Global range | 7-1992 ms, 528 distinct values (88-360 per sample) |
| Lattice adherence (within 1 ms of k×7.8125 ms) | 99.9995% overall, worst sample 99.998% |
| Values below 250 ms (residual artifacts, kept) | 5,993 (0.027%) |
| Global delta entropy | 5.17 bits (2.93-7.34 per sample) |
| Samples with median RR < 600 ms (infants and young children) | 111 of 146 |
| Aggregate decoded SHA-256 (samples concatenated in index order) | `09e7606e93c26d129a7c6f7fabea7b269a5eb7398be7adb96755aaedc1dd23ac` |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/physionet_rr_healthy_holter_intervals_u16` passed with no warnings.
- **Verify:** `bash verify.sh` passed: 146 samples, 22,494,691 values, 44,989,382 bytes. Verify re-parses every source file with its own parser and compares every decoded `<H` value and every index field.
- **Network:** build and verify make no network calls (grep for curl, http, urllib and socket found none).
- **Bytes:** I decoded 7 samples spread across the ID range with `struct`. Adult 000 has a median of 976 ms; infants 4004/4044/4089 have medians of 407-421 ms. The top values sit exactly on k×7.8125 ms, upper-byte values span 0-7, and deltas concentrate on 0, ±1, ±7, ±8 and ±16 ms.
- **Duplicates:**
  - Raw-value 24-window cross-file scan: 12 hits, traced to coincidental steady-state runs (`344,344,344,343` = the 343.75 ms level written by differencing rounded beat times).
  - Lattice-index-space scan with high-variety 32-value windows: 0 cross-file hits, so no subject is a re-rendered copy of another.
- **Rendering variant:** subject 4057 writes lattice levels by truncation (floor) instead of rounding (floor share 1.0, against about 0.25 in all other samples). It is 100% on the same lattice and is 0.86% of the values. I judged it a negligible variant, not a separate regime.
- **Rights:** I opened the fetched project-page HTML and confirmed that the Access Policy and license text sit next to this release's DOI. `LICENSE.txt` is the CC BY 4.0 legal code. The safety flags match accepted PhysioNet precedent.
- **Novelty:** `novelty.py` with both resource URLs and the distinctive terms matched only this staging recipe and its ledger row. `--type heartbeat_rr_interval` returned 0 families, and the vocabulary has no RR or HRV interval family at any width.
- **Strict v2:** STRONG, no redundant series, sibling clones, fill warnings or interleave warnings.
