# PhysioNet CogWear: Muse S (Gen 2) raw dry-electrode EEG potentials (float64)

Raw scalp EEG potentials (uV, 256 Hz) from the four dry electrodes of the
InteraXon **Muse S (Gen 2)** consumer headband, as exported by the Mind Monitor
app, from the PhysioNet **CogWear** release ("Can we detect cognitive effort
with consumer-grade wearables?", project slug `consumer-grade-wearables`,
version 1.0.0).

- One sample = one complete `muse_eeg.csv` recording (one volunteer x
  session x condition): the `RAW_TP9`, `RAW_AF7`, `RAW_AF8` and `RAW_TP10`
  columns as a little-endian `float64` matrix of shape `[4, T]`, stored
  channel-major (all TP9 values, then AF7, AF8, TP10).
- One primary series: `cogwear_muse_s_raw_eeg_uv_4ch_f64`.
- Scope: all 85 `muse_eeg.csv` files in the release (pilot: 10 subjects x
  baseline/Stroop; survey-gamification: 13 subjects x pre/post x
  baseline/Stroop/survey as present), minus any exclusions listed by the build.
- Realized (first build): 85 samples, 0 excluded, 4,942,576 kept rows of
  4,949,517, 19,770,304 values, 158,162,432 B. Smallest sample 33,248
  values (`survey_gamification/11/post/cognitive_load`, 8,312 rows,
  about 32 s, a genuinely short recording that is kept); median 230,592;
  largest 423,024. Dropped: 6,917 all-blank Mind Monitor Elements rows
  (blink, jaw clench, marker) and 24 partially blank rows (12 each in
  `survey_gamification/16/pre/baseline` and `23/pre/survey`, where AF8 and
  TP10 are empty), removed from all four channels together. One header
  variant. No off-lattice values. Kept: 5,928 rows with `HeadBandOn=0.0`
  (12 files, each one block of exactly 494 rows, about 1.9 s; the
  potentials there are real and non-constant) and 3,569 code-0 (railed)
  values. Three files have a backward time step under 1 s and are kept.
  No duplicate, spliced or overlapping file was found.

## Source and license

- Landing page: <https://physionet.org/content/consumer-grade-wearables/1.0.0/>
- Archive: `https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/consumer-grade-wearables-1.0.0.zip`
  (187,856,113 B; `https://physionet.org/content/consumer-grade-wearables/get-zip/1.0.0/`
  redirects here). Only this zip is downloaded. It is 188 MB, while the 85
  CSVs total 2.88 GB uncompressed.
- License: **Open Data Commons Open Database License v1.0 (ODbL)**.
  `LICENSE.txt` in the archive starts with `## ODC Open Database License (ODbL)`
  and `download.sh` checks it. The project page says "Anyone can access the
  files, as long as they conform to the terms of the specified license."

### ODbL attribution and share-alike notice

This collection contains information from the CogWear database
(<https://doi.org/10.13026/5f6t-b637>), which is made available under the
Open Database License v1.0
(<https://opendatacommons.org/licenses/odbl/1-0/>). Any public use of the
extracted samples must credit the database:

> Grzeszczyk, M. K., Blanco, R., Adamczyk, P., Kus, M., Marek, S.,
> Pręcikowski, R., & Lisowska, A. (2023). CogWear: Can we detect cognitive
> effort with consumer-grade wearables? (version 1.0.0). PhysioNet.
> RRID:SCR_007345. https://doi.org/10.13026/5f6t-b637

and the standard PhysioNet citation (Goldberger et al., Circulation 2000).
An adapted database that is distributed publicly must be offered under ODbL.

## Integrity

PhysioNet publishes no hash for the zip itself, so `download.sh` pins:

- the archive size and the SHA-256 of its central directory plus end record
  (`fed6b155…8b4c`, bytes 187,762,847 to EOF, read by a range request);
- the zip metadata of each of the 85 members (compressed size, size, CRC-32,
  local-header offset), in `scripts/muse_members.tsv`;
- the archive's `SHA256SUMS.txt` (sha256 `9d1911da…a9510`, the same file the
  accepted PPG sibling pins), `LICENSE.txt` and `README.md`;
- the SHA-256 of every decompressed `muse_eeg.csv` member against
  `SHA256SUMS.txt`, plus the presence of the needed columns in its header.

No two muse members share a hash in `SHA256SUMS.txt`. `download.sh` writes
the full-archive SHA-256 to `download_check.json`.

## Format and conversion

Mind Monitor CSV, CRLF, 40 columns, no quoting. Example row (abridged):

```
...,RAW_TP9,RAW_AF7,RAW_AF8,RAW_TP10,AUX_RIGHT,...,HeadBandOn,...,Elements,time
...,802.6373626373627,747.032967032967,798.2051282051282,786.1172161172161,952.124542124542,...,1.0,...,,1767084708.81
```

- Columns are located **by header name** in every file. `download.sh` and
  `build.sh` report the number of distinct header variants (the 4 probed files
  share one header).
- Row rule, the same in build and verify: a row is kept iff all four RAW
  fields are non-empty. Rows that fail it are dropped from all four channels,
  so the channels stay aligned. These are Mind Monitor event rows
  (`/muse/elements/blink`, `/muse/elements/jaw_clench`, `/Marker/1`) with only
  `Elements` and `time` filled. All-blank, partially blank and
  Elements-bearing drops are counted per file.
- Each kept field is converted with `float(text)` and stored unchanged. The
  value is **not** recomputed from its ADC code.
- Rows stay in file order (time stamps arrive in Bluetooth packet bursts and
  are only checked, never used to re-sort).

### The 110/273 uV lattice

Every value is an integer ADC code `k` times 1100/2730 uV (= 110/273, step
0.402930402930… uV). Over the probed files the codes ran from 0 to 4,052,
consistent with a 12-bit converter. The CSV prints these with 16 significant
digits, so the parsed double is 0 to ~5 ulp from the correctly rounded
`k*110/273`. In the probe, 79% of values were at 0 ulp, 20% at 1 ulp and a
few hundred at 2-5 ulp (values above ~512 uV print with less sub-ulp
precision). Only about 0.1-0.5% of values are exactly representable in
float32. The values are therefore a coarse lattice published as full doubles.
The integer codes are never published and are not emitted.

The lattice check is the same in build (float arithmetic) and verify (exact
rationals): a value is on-lattice iff `|v*273/110 - k| <= 1e-9` for an integer
`k` in [0, 8191]. Off-lattice values are **kept and counted**. The build fails
if they exceed 1e-4 of all values (the probe found none). The ulp-distance
histogram is reported in `ingest_stats.json`.

## Exclusions and reporting

Each rule below is applied in canonical order (pilot then survey, subject,
pre/post, baseline/cognitive_load/survey). verify re-derives every one.

| rule | excluded when |
|---|---|
| duplicate | the member's SHA-256 equals an earlier member's |
| spliced | time stamps step backwards by more than 1 s |
| overlap | at least 5% of its content-anchored 32-row windows (anchor: crc32 of the packed `<4d` row = 0 mod 32; window counted only if every channel has at least 4 distinct values) also occur in an earlier kept recording |
| degenerate | fewer than 2,560 kept rows (10 s) or a channel with fewer than 16 distinct codes |

A build that excludes more than 6 recordings fails, because the rules would
then need review. The PPG sibling found one byte-identical duplicate and one
spliced file. The muse hashes are all distinct, and the window test is there
to catch splices or copies that are not byte-identical.

These are counted and kept as source material:

- kept rows with `HeadBandOn` other than `1.0`
- code-0 (railed low) values
- small backward time steps (≤ 1 s)
- forward gaps longer than 1 s

## Excluded columns

Delta/Theta/Alpha/Beta/Gamma band powers (derived and repeated over many
rows), AUX_RIGHT/AUX_LEFT (auxiliary inputs), accelerometer, gyroscope,
HSI, battery, HeadBandOn, Elements, time. Empatica, Samsung, questionnaire
and response files in the archive are never opened.

## Novelty and nearest families

- No consumer or dry-electrode EEG family exists locally. Other EEG families:
  `openneuro_ds002778_biosemi_rest_eeg_counts_i32` (BioSemi 24-bit counts),
  `openneuro_ds004584_pd_rest_eeg_f32` (preprocessed float32, off-lattice),
  `openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16` and `eeg_physionet`
  (int16 EDF). The only f64 neural candidate, `dandi_000574` macro iEEG, was
  rejected as a byte-level clone. That material was a smooth, off-lattice
  double. This one is a coarse 12-bit lattice printed as doubles.
- The same CogWear release already feeds
  `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`. That recipe uses a
  different file (`samsung_bvp.csv`), device, quantity and width. Its README
  says the Muse files were not downloaded.
- The float64 width matches the accepted KAIST (k/40960 Pa) and fNIRS lattice
  f64 families. In each, an integer code times a non-dyadic scale is
  published as doubles that do not round-trip float32.

## Questions a reviewer may raise

- **Width honesty.** The information content is about 12 bits per value. The
  published representation is a double that is not float32-exact and is not
  the exact lattice double either. We emit what is published and do not
  invent a narrower code stream.
- **Four channels in one series.** All four channels have the same quantity,
  unit, lattice and rate, laid out as a channel-major matrix, as in
  `openneuro_ds002778`. Frontal channels (AF7/AF8) carry eye blinks and
  temporal ones (TP9/TP10) carry jaw/muscle artefacts, but they are not
  separate compression regimes in unit or scale. If a single representative
  component is preferred, TP9 alone would give about 40 MB.
- **Subjects.** 23 volunteers but 85 natural recordings (8k-100k rows each).

## Scripts

- `download.sh`: fetches the zip (resumable curl into `.part`, stall-based
  abort) and runs `cogwear_muse.py check-download`.
- `build.sh`: runs `cogwear_muse.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs `cogwear_muse.py verify`, an independent re-parse and
  comparison.
- `scripts/muse_members.tsv`: the pinned member table. `scripts/cogwear_muse.py`
  is pure standard library and runs its selftest on synthetic CSVs and zip
  members before every phase.
