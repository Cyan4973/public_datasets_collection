# PhysioNet SensSmartTech ECG lead II int32 development

## Outcome

Accepted `physionet_senssmarttech_ads1298_raw_ecg_lead2_counts_i32` from the immutable PhysioNet SensSmartTech 1.0.0 release.

Each sample is limb lead II of one original-acquisition ECG recording. The values are integer codes on the ADS1298 24-bit ADC scale with the DC-coupled electrode offset kept, sampled at 500 Hz. Locally, ECG so far exists only as 16-bit and 8-bit WFDB (`mitbih_arrhythmia_physionet`, `mitbih_arrhythmia_u8`) and as resampled float32 (`ptbxl_physionet`). This is the first integer ECG family at 32 bits, from a source not previously ingested. The closest accepted regime is DC-coupled 24-bit biopotential counts (`openneuro_ds002778_biosemi_rest_eeg_counts_i32`, EEG). Strict v2 measured the family STRONG.

## Source and rights

- Source: PhysioNet SensSmartTech 1.0.0, https://physionet.org/content/senssmarttech/1.0.0/ (DOI 10.13026/fy9p-n277).
- Files are fetched from the anonymous mirror `https://physionet-open.s3.amazonaws.com/senssmarttech/1.0.0/`.
- Download: the 338 `CSV/*_ecg.csv` files, 174,738,445 B. Each file is pinned by SHA-256 in `scripts/ecg_files.tsv`, and that table is cross-checked against the release `SHA256SUMS.txt` (sha256 `8af809d9…99d6`).
- WFDB/, PPG, PCG, ACC and Demographics files are never fetched.
- License: CC BY 4.0.
  - The release `LICENSE.txt` is the CC BY 4.0 legal code (sha256 `9a78e7f2…5fb2`, listed in SHA256SUMS.txt).
  - `README.txt` states "Licence: Creative Commons Attribution 4.0 International Public License".
  - The PhysioNet page lists the project as open access, not credentialed.
- Safety: de-identified healthy-volunteer ECG. Files are named by subject number and time of day only, and no demographics are emitted.

## Shape and conversion

- Natural record: one `CSV/<subject>_<HH-MM-SS>_ecg.csv` recording of about 30 s, with CRLF lines and the header `t,lead_I,lead_II,v3,v4`. Its lead_II column is one sample.
- Conversion:
  - Exact header check; every lead cell must match `^-?[0-9]+$` and fall in the signed 24-bit range.
  - lead_II is written unchanged as int32 LE: no gain, offset removal, resampling or re-filtering.
  - The canonical order is (subject, time).
- Publisher processing, disclosed in the manifest and README: the release README says the ECG was low-pass filtered at 150 Hz and notch filtered at 50/100/150 Hz before export. The codes are therefore publisher-filtered ADC-scale integers, not bit-exact register words. The ADC gain is undocumented, so no unit is claimed.
- Time axis: `t` is used only for quality checks and is not emitted.
  - 16 gaps of 10 to 34 ms in 7 recordings are counted, not filled.
  - One file (6_11-05-07) has 4 corrupt backward stamps with continuous lead values; they are counted and the rows kept.
- Lead I, V3 and V4 are range-checked but not emitted, to avoid sibling clones.

## Accepted output

- Source recordings validated: 338 (32 subjects, 5 to 20 recordings each)
- Excluded: 0
- Primary samples: 338
- Primary values: 5,068,011
- Primary bytes: 20,272,044
- Sample size: minimum 14,260, median 14,996, maximum 15,018 values
- Value range: −303,515 to +236,416 codes
- Values outside int16: 2,885,415 (56.9%); 93 recordings lie entirely inside int16
- Per-recording span: 8,017 to 140,324 codes (median 21,931)
- Aggregate output SHA-256: `0c843c669f0596611bffe97d42c11439401011865770e6eb75fc2a56d3e6f4a3`
- Strict v2: STRONG
  - best_bf 3.06, top operation `zl.range_pack`, gap_pct +0.58
  - Nearest family: `local:nasa_pds_mer_mb_edr_moessbauer_spectra_i32`, fdist 0.497 (not a clone)
  - No redundant, sibling, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it and it succeeded. It re-parses every CSV independently (manual split plus `struct`, no csv module) and matches the sample bytes, index statistics, ingest stats, aggregate hash and manifest totals.
- **build.sh:** it contains no network calls and reads only `.data/downloads`.
- **Bytes**, inspected with `struct` in /tmp:
  - The first CSV row of 1_10-09-54 (lead_II −37739) equals the first int32 of its bin.
  - Values are ECG waveforms with physiological steps (median |Δ| 48 to 381 codes, max 4,345).
  - Wide spans are DC baseline wander: 1 s window means move by about 100k codes, while each window spans 10k to 30k. There is no gain change.
  - Signed bits needed per recording range from 14 to 20, so the int32 width is honest for a 24-bit source.
  - Nothing degenerate: longest identical run is 3, gcd of differences is 1 in all recordings, no duplicate prefixes, no saturation.
- **Rights:** I read the downloaded LICENSE.txt and README.txt and fetched the PhysioNet project page; all three confirm CC BY 4.0 and open access. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus, a tool bug outside this recipe.
  - `--terms senssmarttech polycardiograph ADS1298` finds only this candidate, and a manual manifest grep finds no reuse of the release.
  - `--type surface_biopotential` finds only 8/16-bit WFDB ECG and EMG and PTB-XL float32. There is no instrument or archive match.
  - Today's rejection of `physionet_earh_lynx24_abr_scalp_counts_i32`, a clone of 24-bit PCM audio, does not apply: this series measures far from every family.
- **Minor note:** the dataset_id contains "raw" although the codes are publisher-filtered. The name, description and README state the filtering accurately, so this is not blocking.
