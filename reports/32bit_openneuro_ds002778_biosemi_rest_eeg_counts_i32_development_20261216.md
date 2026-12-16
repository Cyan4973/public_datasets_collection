# OpenNeuro ds002778 BioSemi raw 24-bit scalp EEG counts (int32): development report

## Outcome

Accepted `openneuro_ds002778_biosemi_rest_eeg_counts_i32`. The recipe collects the native BioSemi ActiveTwo BDF resting-state recordings of the CC0 dataset "UC San Diego Resting State EEG Data from Patients with Parkinson's Disease" (OpenNeuro ds002778 v1.0.4).

This family is distinct from the accepted `openneuro_ds004584_pd_rest_eeg_f32`. That recipe holds filtered, Pz-referenced EEGLAB float32 volts from 63 channels. This one keeps the raw, unreferenced (CMS/DRL), DC-coupled 24-bit ADC counts, which carry large electrode-specific DC offsets with the EEG modulation on top. No BioSemi or raw-24-bit EEG integer family existed locally or downstream at any width. The existing scalp EEG families are 16-bit EDF (`eeg_physionet`, `chbmit_physionet`) and the float32 ds004584 recipe.

## Source and rights

- Source: anonymous public S3 bucket `s3://openneuro.org/ds002778/`. Every object is fetched with a pinned `?versionId=`.
- License: CC0. The pinned `dataset_description.json` (versionId `Wup0bJJGT29TKG.1BaQLCO_ACweq47lB`, MD5 `9c11d5aebc29faeedab9240a43e66ccc`) declares `"License": "CC0"` and DOI `10.18112/openneuro.ds002778.v1.0.4`. download.sh and build.sh both re-check License, Name and DOI.
- The dataset README asks users to email the curator before publishing clinical analyses. The README itself says the data are freely available and that the authors cannot stop publication, so this is a courtesy request, not a license term.
- Privacy: only raw counts and the pseudonymous BIDS labels from the public object keys are emitted. No participants.tsv, demographics, UPDRS scores, BDF header text or acquisition dates are emitted.

## Shape and conversion

- Natural record: one subject-session BDF recording, 181-292 one-second records at 512 Hz.
- Each sample is a C-order `[32, 512*R]` little-endian int32 matrix of the 32 scalp electrodes (Fp1..Cz, BDF slots 1-32), channel-major.
- Every 3-byte two's-complement count is sign-extended losslessly. Nothing is scaled, re-referenced, offset-corrected or filtered.
- EXG1-8 (external bipolar electrodes) and the Status trigger word are excluded.
- Every kept file must pass a strict layout check: `24BIT`, ns=41 with fixed labels, 512 samples per record, record duration 1 s, digital ±2^23, physical ±262144 µV, prefilter `HP: DC; LP: 104 Hz`, size = 10752 + nrec×62976. Any deviation is fatal.
- Two of the 46 bucket files (sub-pd6 ses-on and sub-pd16 ses-on) are 2020 re-exports with an empty version field, digital range -32768..32767 and per-channel physical scaling. They are a different representation, so they are excluded. `discover.sh` reproduces this classification from header range requests alone.

## Accepted output

- Series: `biosemi_scalp_eeg_counts_i32` (primary, native_numeric, int32 LE)
- Samples: 44 (16 ses-hc, 13 ses-on, 15 ses-off)
- Primary values: 140,705,792
- Primary bytes: 562,823,168
- Sample size: minimum 2,965,504 values, median 3,129,344, maximum 4,784,128
- Value range: -865,363..870,161
- Values outside int16: 125,872,533 (89.46%)
- Channel DC offsets: -849,513 to +865,730 counts, median -50,590
- Distinct values per channel: 2,276-45,413, median 9,607
- Railed channels: 0; flat channels: 0
- Download: 541,310,976 BDF bytes plus the 350-byte description
- Strict v2: STRONG; nearest family `ourairports_elevation_ft`, fdist 0.4865, d_bf 0.22, gap_pct -0.11

## Judge checks

- Ran `python3 tools/autocollect/gate.py staging/openneuro_ds002778_biosemi_rest_eeg_counts_i32`: PASS, no warnings.
- Ran `bash staging/openneuro_ds002778_biosemi_rest_eeg_counts_i32/verify.sh`: `verify ok: samples=44 values=140705792 bytes=562823168 fraction_outside_int16=0.894580`.
- build.sh reads only `.data/downloads/...` and makes no network calls. verify_biosemi.py is independent of the build module and checks every output byte against the source.
- Decoded 4 samples (hc, pd ses-on ×3) with stdlib `array`/`struct`:
  - Byte 3 takes only the values 0x00 or 0xFF (pure sign extension). Byte entropies are b0 8.0, b1 ≈ 7.7, b2 ≈ 2.9 bits.
  - Channel means range from -594k to +302k counts with standard deviations of 1k-7k counts. Median step between samples is 35-133 counts.
  - Step sizes at record boundaries match mid-record step sizes, which confirms the BDF demultiplexing is correct.
- Across all 44 samples:
  - no railed or flat channels, and a longest flat run of 5;
  - no two DC-offset vectors are close (closest pair differs by 217k counts);
  - no 64-step window of differences is shared between samples, so there are no shifted duplicates.
- Fetched the live `dataset_description.json`: MD5 matches the pin and it declares License CC0. Read the dataset README; the email request is a courtesy.
- Range-fetched the 10,752-byte header of excluded sub-pd6 ses-on: empty version field, digital range -32768/32767, per-channel physical ranges (e.g. -453.886..184.605) and NaN prefilters, which confirms the exclusion.
  - Minor documentation note: the manifest's description of the two excluded files calls them "from a 50 Hz-mains site". The header does not show this (the recording field is just `Startdate 22-Apr-2020` and the prefilters are NaN). The claim is unverified but does not affect the kept bytes.
- Novelty (`novelty.py` with the URL, the terms, `--type/--instrument/--archive` and `--vocabulary`): no prior ds002778 or BioSemi entry anywhere. Same measurement type exists only as 16-bit EDF and as ds004584 float32 volts. Downstream le-u32 has no EEG. Labelled `new_content_same_modality`, with a new instrument line and a distinct raw-count representation.
