# PhysioNet ecg-spider-clip BITalino skin conductance float64 development

## Outcome

Accepted `physionet_ecg_spider_clip_bitalino_skin_conductance_lattice_f64` from the pinned PhysioNet release "Electrocardiogram, skin conductance and respiration from spider-fearful individuals watching spider video clips" 1.0.0 (Ihmig et al., Saarland University, 2020, DOI 10.13026/sq6q-zg04). It is accepted after one doc-only repair cycle.

This is the corpus's first BITalino family and its first 64-bit electrodermal-activity family. The only other EDA family is `physionet_bigideas_e4_eda_f32`: an Empatica E4 at 4 Hz with float32-exact values. This recipe comes from a different instrument and archive, runs at a 25× higher rate, and uses a non-dyadic 10-bit lattice.

## Source and rights

- Source: `https://physionet.org/files/ecg-spider-clip/1.0.0/VPxx/BitalinoGSR.txt`, 57 files, 434,606,841 B.
  - Each file is pinned by exact size and by the SHA-256 listed in the pinned release `SHA256SUMS.txt` (19,628 B, `8126f340…f823`).
- License: ODC-By 1.0.
  - `LICENSE.txt` is 20,402 B with SHA-256 `86c0ad30…ab06`; it is hash-pinned and cross-checked against `SHA256SUMS.txt`.
  - The landing page states "Anyone can access the files, as long as they conform to the terms of the specified license." and "Open Data Commons Attribution License v1.0".
- Safety:
  - The study had ethical approval from Saarland University.
  - Participants gave written informed consent, including consent for publication.
  - The data is a "minimal anonymized dataset" with folders named only VPxx, and `subject_groups.csv` is not fetched.

## Shape and conversion

- Natural record: one subject's complete BITalino EDA session file. One sample per subject, every row in file order.
- Primary field: column 1, skin conductance in µS. This is the publisher's transfer-function output, written as 15-significant-digit decimals.
  - Each value is parsed with correctly rounded `float()` and stored as little-endian IEEE-754 float64.
  - Nothing is snapped, offset-corrected, resampled or de-duplicated.
  - The negative sensor-offset region documented by the publisher (-12.6 to 41 µS) is kept.
- Every kept value lies on `v = -12.5689449347195 + k · 50/(0.94·1024)` µS with k = 0..1023. The step is non-dyadic, so 0 % of values are float32-exact and f64 is the published width.
  - The same position was accepted for the cogwear Muse EEG, openneuro fNIRS and dandi_001211 accelerometer lattice-f64 families.
- Not emitted: timestamps, the constant `Raw` label, and the ECG, respiration and trigger files. The ECG and respiration values are dyadic and float32-exact, which is a different regime.
- Keep rule, applied identically by build and verify: a subject is excluded whole if it is malformed, out of [-20, 60] µS, below 99.9 % on-lattice, above 1 % float32-exact, shorter than 1,000 rows, or bit-constant.
  - Only VP80 is excluded. It uses a dyadic 100/1024 µS step, with 0 of 209,650 rows on the lattice and 100 % float32-exact.

## Accepted output

| Measure | Value |
|---|---|
| Subjects published | 57 |
| Subjects kept | 56 (VP80 excluded, `off_bitalino_eda_lattice`) |
| Primary values | 12,919,821 |
| Primary bytes | 103,358,568 |
| Sample size | 196,639 values (VP41) to 405,454 values (VP64); median 224,516.5 |
| Session length | 32.8 to 67.6 min (publisher: about 35 min) |
| Global range | -12.5689449347195 to 40.3628203578337 µS |
| Negative values | 3,172,166 (24.6 %) |
| Subjects never negative | 18 |
| Distinct levels per subject | 81 (VP47) to 751 (VP68) |
| Repeat (hold) fraction | 69.8 % (VP72) to 89.2 % (VP29) |
| Off-lattice values in kept files | 0 |
| Float32-exact values | 0 |
| Aggregate decoded SHA-256 | `1bf21cea094838a02cbee692ddee9fea227175c2e4c8f667bcf40965d9bc7464` |

Subjects VP39 and VP47 are entirely negative.

Strict v2 verdict is STRONG:
- nearest family `noaa_coops_water_temperature_f64` at fdist 0.4498;
- best_bf 76.33, top op `zl.delta_int`, Transformer gap +16.66 %;
- no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` myself and it exited 0 in about 15 s. Its independent re-derivation produces the same sample bytes, with the same index fields, exclusions and totals.
- **No network in build:** `build.sh` and `verify.sh` read only local pinned files.
- **Byte decode:** I decoded all 56 samples with `struct`.
  - Every payload SHA-256 matches its index row.
  - The worst lattice deviation is 1.7e-12 codes, and 1,014 codes are used (0..1019).
  - Code steps: 0 for 83.3 % of transitions, ±1 for 16.1 %.
  - The 15 jumps of 40 codes or more are end-of-session saturation (VP03 jumps to code 1019, VP11 drops to code 0) or phasic transients.
  - The largest single-value share is 9.7 %; the longest hold is 11 s.
- **Doc figures:** I re-measured every corrected figure in the manifest and README, and all agree with the bytes.
- **Natural records:** I parsed the raw timestamps.
  - Each file's span equals n/100 s, and no gap exceeds 3 s, so each file is one continuous session; VP64 is a long session, not two joined ones.
  - The 0.89 s-bounded timestamp decreases in VP02–VP15 come from how the host software prints timestamps; the values are not reordered.
- **Duplicates:** no 512-value window repeats across subjects.
- **Rights:** I read the downloaded LICENSE.txt and saved landing page myself, and confirmed the ODC-By text, the hash match, the open access policy, the consent and the anonymization. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` finds no match outside this candidate, locally or downstream.
  - `--url` crashes in `normalize_url` (tool bug), so I grepped `datasets/`, `attempts/` and the ledger for the host path by hand and found nothing.
  - `--type electrodermal_activity` returns only the 32-bit E4 family.
  - I label it `new_content_same_modality`, following the cogwear and fNIRS precedent.
