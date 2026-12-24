# Bewick's swan GNSSlogGPRS collar accelerometer int8 development

## Outcome

Accepted `movebank_bewick_swan_gnsslog_acc_raw_i8` from the CC0 Movebank Data Repository package for Nuijten et al. (2020), *Less is more: on-board lossy compression of accelerometer data increases biologging capacity*, J. Anim. Ecol. 89:237-247.

This is the first local family of raw animal-borne accelerometer codes at 8 bits. It is not a new modality:
- 8-bit raw tri-axial accelerometry already exists as `physionet_wearable_exam_stress_e4_acc_i8` (Empatica E4 human wrist).
- Raw biologging accelerometry already exists at 16 bits as `movebank_greylag_eobs_acc_raw_u16` (e-obs 12-bit ADC).

The novelty is a new source and instrument line: madebytheo GNSSlogGPRS v2.5 neck collars on wild swans, 20 Hz 2-s bursts. The 8-bit Movebank neighbour `movebank_lotek_collar_activity_xy_u8` holds firmware 5-minute activity summaries, not raw g samples.

## Source and rights

- Package: https://datarepository.movebank.org/handle/10255/move.1017 (Movebank study 1030734949, "Biotelemetry of Bewick's swans"), doi:10.5441/001/1.8ms7mm80
- Primary file: `Biotelemetry of Bewick's swans-acceleration.csv`, DSpace bitstream `9bf9bc58-f748-41bb-9af4-9c74990420de`
  - Bytes: 102,168,058
  - Published MD5 (also the ETag): `b1feaec2453b9e968f915f48ce36239e`
  - SHA-256: `44f2f322ee3b6e4190fc2fa96ec4a80c07725d01e91f91355975e042aeb784d3`
- Auxiliary pinned files: `reference-data.csv` (1,681 B) and `README.txt` (14,197 B). `accessory.csv` (on-board summary statistics) and `gps.csv` are never fetched.
- License: CC0 1.0. The DSpace item has `dc.rights` = "CC0 1.0 Universal" and `dc.rights.uri` = http://creativecommons.org/publicdomain/zero/1.0/. The package README says "This data file is licensed by the Creative Commons Zero (CC0 1.0) license" and lists the acceleration CSV among the package files. download.sh re-checks both on every run.

The abstract says "bouts of 2 s of both raw ACC data and summary statistics were collected in parallel". The `accelerations-raw` column holds the raw bouts. The summary statistics are in a separate Dryad package and are not used.

## Shape and conversion

Each CSV row is one 2-s burst: axes `XYZ`, 20.0 Hz per axis, 120 space-separated 3-decimal g values (40 per axis, XYZ-interleaved).

**Value conversion.**
- Every value is code × 0.0234375 g (6 g / 256).
- It is inverted exactly with `code = round(v/0.0234375)`. A token is accepted only if `format(code*0.0234375, '.3f')` reproduces it.
- The check is exact string equality because the 3-decimal rendering leaves residuals of up to 0.021 LSB.
- Off-lattice, malformed or out-of-range tokens are fatal.

**Sample assembly.**
- The natural record is one swan's deployment log: bursts sorted by (timestamp, event-id) and concatenated with gaps unfilled. This matches the accepted greylag e-obs precedent.
- Each record is de-interleaved into two single-axis series: X (offset 0) and Z (offset 2, which carries the ≈1 g gravity offset).
- Y (offset 1) is omitted as the horizontal sibling of X.
- Output is raw int8, the tag's native ADC width.

## Accepted output

- Source rows validated: 112,936, all XYZ / 20.0 Hz / 120-value; 0 dropped, 0 identical duplicates, 0 same-timestamp conflicts
- Swans: 10 of 10 (tags 6213, 6229, 6230, 6232-6237, 6239), each 2017-02-01..2017-05-31 (234E ends 2017-05-30 11:00)
- Bursts per swan: 10,343..11,520
- Primary series: `swan_collar_acc_x_i8` (10 samples, 4,517,440 values) and `swan_collar_acc_z_i8` (10 samples, 4,517,440 values)
- Primary samples: 20
- Primary values and bytes: 9,034,880
- Minimum sample: 413,720 values
- Median sample: 456,740 values
- Maximum sample: 460,800 values
- Distinct codes per sample: X 240-253, Z 193-234; mode share X ≤ 2.3%, Z ≤ 6.7%
- Aggregate SHA-256: `ea3cd941f34027d7292b1f8d14f3a83b8ebbc5677d612fc9b3fb1c84b6ea4ef9`
- Strict v2: OK
  - X: nearest `lotek_activity_xy_u8`, fdist 0.2975; best_bf 1.82; gap −0.58%
  - Z: nearest librequake BSP lightmap, fdist 0.2326, d_bf 0.052, c_top3 0.059; best_bf 2.02; gap −6.48%
  - No redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` and it succeeded, re-deriving every byte with the independent split parser and lookup table. build.sh and swan_acc.py use no network modules.
- **First burst:** a struct decode of the first X values of 213E (23, 28, 16, 7, 5) matches the first CSV burst tokens (0.539, 0.656, 0.375, 0.164, 0.117).
- **Axis statistics from the source:**
  - Z mean is 13-24 codes, with mode 38-44 (≈1 g).
  - X has a swan-dependent mode (±30-38 or ≈0) and sd ≈ 26.
  - Y has mean ≈ 0 and sd ≈ 20. It resembles X; the omission was not measured by Strict v2 but is conservative.
- **Scale and rest bursts:**
  - The median per-burst mean |a| is 43.5 codes = 1.02 g, which confirms the 6 g/256 scale.
  - About 7% of bursts are constant on one axis. Their full-vector |g| is 38-47 codes, so they are genuine motionless rest, with no all-zero bursts.
  - Repeated bursts (within a swan ~7%; across swans < 1%) are these rest bursts.
- **Rights:** I read the CC0 evidence directly in the downloaded item.json and README.txt.
- **Novelty:**
  - `novelty.py --url` crashed on a Python 3.14 urlparse bug.
  - A grep of datasets/, staging/, the registry and the ledger for the bitstream uuid, handle, DOI suffix and item uuid found only this candidate.
  - `--terms` found no local or downstream family for the source.
  - `--type` finds only the 16-bit greylag recipe.
  - The label is new_source because 8-bit accelerometry (E4 wrist) exists.
- **Nits, not blocking:**
  - The README "Output" section says sample lengths "vary with tag lifetime", but its "Realized scope" section correctly says they differ only through missing bursts.
  - The total volume is modest (9 MB) because the published package covers only Feb-May 2017 for 10 swans.
