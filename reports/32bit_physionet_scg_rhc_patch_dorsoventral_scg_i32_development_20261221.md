# PhysioNet SCG-RHC patch dorso-ventral seismocardiogram int32 development

## Outcome

Accepted `physionet_scg_rhc_patch_dorsoventral_scg_i32` from the immutable PhysioNet SCG-RHC 1.0.0 release (DOI 10.13026/133d-pk11).

The recipe has one primary series, `scg_rhc_patch_acc_dv_i32`: the complete `patch_ACC_dv` channel of every processed record. That channel is the dorso-ventral axis of a custom chest-worn wearable patch's triaxial accelerometer, the classical seismocardiogram axis.

It is the first 32-bit seismocardiography family. The only other SCG material is `physionet_cebsdb_scg_i16`, which is 16-bit, from a different source, with a different instrument (Biopac MP36 with LIS344ALH at 5 kHz) and range-normalized codes. Novelty kind is therefore `new_source`.

## Source and rights

- Source: https://physionet.org/files/scg-rhc-wearable-database/1.0.0/processed_data/, 83 `<record>.hea` + `<record>.dat` (frame-interleaved WFDB format 32, 4,141,316,960 `.dat` bytes in total).
- Pins:
  - `SHA256SUMS.txt`: sha256 `3ae22f5e…7b93`, 766 entries.
  - `RECORDS`: `229289d2…fa3a`.
  - `LICENSE.txt`: `86c0ad30…ab06`.
  - Every `.hea`/`.dat` sha256 is pinned in `scripts/records.tsv` and cross-checked against `SHA256SUMS.txt`.
- License: Open Data Commons Attribution License v1.0. The project page says: "Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0." The release `LICENSE.txt` begins `# ODC Attribution License (ODC-By)`.
- Safety:
  - The page states PHI was removed and dates were shifted.
  - Headers carry no comments.
  - The per-record `.json` clinical sidecars are not fetched.
  - Samples hold only the accelerometer waveform.

## Shape and conversion

- **Natural record:** one processed record `TRMxxx-RHCy`, i.e. one right-heart-catheterization session. Later sessions of the same patient (RHC2-RHC4) are separate records.
- **Signal location:**
  - `patch_ACC_dv` is located by name in each header (nsig varies 7-22; it is signal index 3 in all 83).
  - The header must declare format 32, gain 100000, baseline 0, units mg, block 0 and fs 500.
- **Download projection:** `download.sh` streams each `.dat` once and checks its sha256 in the same pass. It keeps only the column (exact stored bytes), checks length = nsamp, first value = header init and the 16-bit WFDB checksum, writes a provenance JSON, and deletes the `.dat`.
- **Build:** `build.sh` emits each column byte-for-byte as one little-endian int32 `.bin`, with no trimming, filtering or unit conversion.
- **Representation:** the publisher's synchronized, 500 Hz-resampled fixed-point rendering (1e-5 mg per code), not raw ADC counts. The low digits are processing residue: delta gcd 1, no lattice. The raw patch data exist only as MATLAB `.mat`.

## Accepted output

| Quantity | Value |
|---|---|
| Records validated | 83 of 83 (73 patients) |
| Records skipped | 0 |
| Primary samples | 83 |
| Primary values | 69,585,583 |
| Primary bytes | 278,342,332 |
| Minimum sample | 106,501 values |
| Median sample | 688,501 values |
| Maximum sample | 2,609,001 values |
| Per-record median value | 70.8M-99.6M codes (708-996 mg) |
| Series median max abs value | 103,051,621 |
| Aggregate decoded SHA-256 (index order) | `36ac9565aae628bd0e5f06202078055b20ca2502eac0e26b7d3abbefb161f5d7` |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** the judge re-ran `verify.sh`: verify ok, 83 / 69,585,583 / 278,342,332, `dat_reextracted=0`.
  - The `.dat` files are deleted after projection, so verify relies on the header sha256, the column sha256 against download-time provenance (which carries the pinned `.dat` sha256), length, init and the WFDB checksum.
  - The download log confirms one pass over all 83 `.dat` files with sha256 + init + checksum checks, xargs exit 0. The `TRM001` lines in the log come from the synthetic selftest.
- **Build path:** build and verify read only local files. The scripts contain no network imports and no credentials.
- **Bytes** (stdlib `struct` on spread samples and all 83 records):
  - Gravity-dominated values of 0.71-1.0 g, the dorso-ventral axis of supine patients.
  - Median |delta| about 27k-65k codes.
  - The most significant byte is nearly always 0x05, so the upper bytes are genuinely used.
  - Delta gcd is 1. Sorted-distinct gaps of 1 rule out a float32 quasi-lattice and a widened lattice.
  - Mean |d2| is flat across phases mod 2-5, so there is no integer-factor upsampling artefact.
  - Distinct fraction is 0.54-0.97.
  - No duplicate sha256, and no cross-sample overlap in head, middle or tail 16-value probe windows.
- **Blemish:** TRM159-RHC1 ends with about 2 min of motion and ±2048 mg rail artefact, then a 157.7 s constant hold (78,843 samples at 32,658,203).
  - This is source content of the published processed file, 0.11% of series values.
  - It stays within the recipe's own zero-delta limit of 0.20.
  - All other records have zero-delta fraction at most 1.1e-4. Five records show motion excursions to negative values.
- **Rights:** the project page was fetched; the local `LICENSE.txt` hash and first line match; there are no `.json` files under `processed_data/`.
- **Novelty:**
  - `novelty.py --terms` returns only the CEBS 16-bit SCG family and its downstream twin. `--type`/`--instrument` return 0 matches.
  - `--url` crashes ("Invalid IPv6 URL") inside the tool's URL normalization; this is a tool bug that needs fixing separately.
  - Grep of `datasets/`, `attempts/`, `pipeline/`, the downstream registry and the 32-bit downstream listings finds no SCG-RHC.
- **Breadth** (Strict v2, measured by the driver):
  - Verdict OK: best_bf 1.648, top op `zl.range_pack`, gap_pct -1.38.
  - Nearest is `stereo_a_impact_mag_rtn_bfield_f32` (fdist 0.138, d_bf 0.0513, c_top3 0.052). It is not a clone, but the margin is thin.
  - The redundant, sibling, fill and interleave lists are all empty.
- **Documentation inaccuracy:** the README caveat quotes the screener's fdist estimate of about 0.17. The measured nearest fdist is 0.138.
