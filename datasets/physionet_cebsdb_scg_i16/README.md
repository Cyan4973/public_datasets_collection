# physionet_cebsdb_scg_i16

The seismocardiogram (SCG) channel of PhysioNet's **CEBS database v1.0.0**
(Combined measurement of ECG, Breathing and Seismocardiograms), stored as the
release's native signed-int16 WFDB codes. There is one sample per distinct
5-minute session recording, 21 samples in total.

- Source: https://physionet.org/content/cebsdb/1.0.0/ (DOI 10.13026/C2KW23),
  fetched from the official anonymous mirror
  `https://physionet-open.s3.amazonaws.com/cebsdb/1.0.0/`.
- License: Open Data Commons Attribution License v1.0. The project page states
  "License (for files): Open Data Commons Attribution License v1.0" and
  "Anyone can access the files, as long as they conform to the terms of the
  specified license". `download.sh` re-checks the page.
- Instrument: Biopac MP36, channel 4. The sensor is a LIS344ALH triaxial
  accelerometer on the chest, recorded through a 0.5–100 Hz analog band and
  sampled at 5 kHz. Subjects lay supine and still (README.txt of the release).

## What is collected

| | |
|---|---|
| series | `cebs_scg_chest_accel_5khz_i16` (primary, int16 LE) |
| records | b001 (basal, subject 1) and p001–p020 (5 min after music, subjects 1–20) |
| samples | 21: one complete SCG channel per recording |
| values | 31,360,050 (b001 has 1,360,050; each p record has 1,500,000) |
| primary bytes | 62,720,100 |
| download | about 251 MB (21 × .hea/.dat, RECORDS, SHA256SUMS, 19 evidence headers, license page) |

### Record selection: an upstream duplication

The release lists 60 records: b001–b020 (5-min basal), m001–m020 (~50-min
music listening) and p001–p020 (5-min post-music). In `SHA256SUMS.txt`,
**b002.dat–b020.dat have the same SHA-256 as p002.dat–p020.dat**, so the files
are byte-identical. The headers differ, and the shared data matches the four
16-bit WFDB checksums of the **p** headers, not those of the b headers.
Authoring checked this on b002, and `validate_download.py` checks all 19 pairs.
The original basal recordings of subjects 2–20 are therefore not in the
release. The recipe takes the shared content once, under the p name, because
that header describes it. b001 and p001 are distinct and both kept. This
gives 21 distinct 5-minute recordings, all from the same instrument chain and
protocol. The candidate card had assumed 40 (20 b + 20 p). If upstream ever
fixes the duplication, `validate_download.py` fails and the selection must be
revisited.

### Why the m records are left out

The 20 long m records (~2.39 GB of .dat, ~600 MB of SCG) are the same sensor,
but their stored codes fall into a different and mixed scaling regime.
Header SCG gains run from 32.8 to 1815 codes/mV. Range probes (5 s windows,
2026-11-30) found:

- m003 and m009 at gain 32.7675 with baseline 0: lattice step 1, amplitude
  of only ±400 codes;
- m001 and m014: small swings around a large offset;
- the rest: steps of about 30–110.

The short sessions all span the full ±32767 range on a step of 38.08–151.0. Bundling
the m records would mix regimes. A separate m series would itself be mixed and
would cost about 10× the download. They are excluded rather than forced in.

## Representation and width honesty

- Samples are the stored WFDB format-16 codes, unchanged: not converted
  through the gain, not divided by the step, not re-centred.
- Each record was published range-normalised, so its extremes sit at
  ±32767, with a handful of rail values per record that are counted in the
  index. The codes therefore lie on a **per-record lattice with a real-valued
  step** of 38.08–151.0 codes in the realized build: 75.154 in b001, exactly
  151 in p001, 49.647 in p004, 38.080 in p008. In 20 of the 21 records
  the step equals header gain / 32.768 (to 4 digits), i.e. a common physical
  quantum of 1/32.768 mV-equivalent rescaled per record. p007 is the
  exception: its step is header gain / 65.536, a physical quantum half as
  large. In stored codes its step (48.83) still lies inside the common
  38–151 range. A non-integer step means
  the delta gcd is usually 1.
- That leaves only **430–1648 distinct levels per record, roughly 9–11
  effective bits** inside the 16-bit container. This family does not have
  16-bit effective resolution.
- Per-sample index fields: `dominant_step` (most common gap between
  consecutive distinct levels), `estimated_step` (real-valued),
  `lattice_fit`, `dominant_abs_delta`, `distinct_values`,
  `zero_delta_fraction`, `header_gain_per_mv`, `header_baseline`,
  `rail_low_count`, `rail_high_count`, `invalid_sample_count`.
- Header gains for the kept SCG channels are 1247.8–4948.0 codes/mV.

### Two noise floors within the one lattice regime

The 21 records share the channel, sensor, sampling rate, session protocol and
quantization regime, but they differ in sample-to-sample noise:

- **Smooth (4 records: b001, p001, p002, p007):** zero-delta fraction
  0.39–0.56, long equal-value runs, and a second-difference SD below the
  first-difference SD (about 35–106 vs 72–119 codes on the first 100 s).
- **Broadband noise (17 records: p003–p006, p008–p020):** zero-delta fraction
  0.096–0.121, and a second-difference SD above the first-difference SD
  (about 170–640 codes). That means a white-ish component of roughly 3–10
  lattice steps on top of the cardiac waveform.

No record shows sample-and-hold or periodic duplication: the zero-delta
fraction is flat across phases for periods 2–5. The difference is in the
recordings themselves, not a local transform. The records are kept as one
series rather than split off into a 4-record subseries;
`zero_delta_fraction` in the index identifies the group of each sample.

## Homogeneity assertions (build and verify)

Every kept SCG channel must satisfy all of the following:

- the dominant gap between consecutive distinct levels (rails excluded) is
  between 30 and 200 codes;
- at least 99% of non-zero |delta| values lie within 1 code of a multiple of
  the real-valued step estimated from those gaps (all 21 records reach 100%).
  The step comes from the level gaps, not from |delta|, because in the noisy
  records the most common |delta| is a multiple of the step (p004: 149 ≈ 3 ×
  49.65);
- it has 64–2048 distinct values;
- at least 5% of samples are value changes;
- at most 1% are rail values.

A record outside this regime fails the build. It is not silently dropped.

## Header quirks handled

- Header lines carry trailing spaces, and comment lines such as
  `#Baseline for subject 1` are present. The parser strips lines and skips
  comments.
- The SCG signal is selected by its header description `SCG`. The recipe
  requires exactly four signals `I, II, RESP, SCG` at 5000 Hz, format 16.
- The header's ADC resolution, ADC zero and initial-value fields are all 0.
  The initial value does not match the data, so it is not checked. The
  16-bit WFDB checksum of all four signals is checked.

## Scripts

- `download.sh` runs a liveness range-GET, then:
  - pins SHA256SUMS.txt and checks every file against it;
  - fetches the 21 kept records and the 19 b002–b020 headers (evidence only);
  - checks the license page;
  - runs `scripts/validate_download.py`, which checks the header layout,
    frames × 8 sizes, all WFDB checksums and the b/p duplication pattern, and
    writes `download_inventory.json`.
- `build.sh` runs `scripts/cebs_build.py`, which works from local files
  only. It writes the samples, `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` runs `scripts/cebs_verify.py`, which does not import the
  shared module. It has its own header tokenizer, struct decoder and lattice
  estimator, re-derives every sample byte and index field, and checks the
  manifest totals and floors.

## Novelty

`novelty.py --url https://physionet.org/content/cebsdb/1.0.0/ --terms
seismocardiogram cebsdb SCG` finds no cebsdb or seismocardiogram material in
any layer; only the shared host physionet.org matches. The nearest local
families are:

- `physionet_circor_pcg_i16`: heart-sound audio;
- the ECG families (`mitbih_arrhythmia_physionet`, `ptbxl_physionet`);
- generic accelerometer streams (`zenodo_accelerometer_pcm16`).

None of these is a cardiac-mechanical chest-accelerometer signal.
