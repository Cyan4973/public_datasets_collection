# Météo-France high-resolution radiosonde ascent pressure int32 development

## Outcome

Accepted `meteofrance_rs_hr_ascent_pressure_pa_i32`. It contains complete high-resolution (2 s) operational radiosonde ascents from the Météo-France upper-air network. The emitted quantity is per-level pressure `p_niv`, in integer pascals on a 10 Pa lattice, with one ascent per sample stored as little-endian int32.

This is the first atmospheric sounding family in the local corpus. In-situ vertical profiles with a pressure coordinate already exist for the ocean (`argo_gdac_ctd_profiles_f32`), so the novelty is labelled `new_source`. Strict v2 measured the series as STRONG: the nearest family is at fdist 0.84, best depth-3 ratio is 13.38 via `zl.delta_int`, and the transformer gap is -0.03%.

## Source and rights

- Source: Météo-France "Radiosondages" open-data dataset, https://www.data.gouv.fr/datasets/radiosondages-1
- Objects: `https://meteofrance.s3.sbg.io.cloud.ovh.net/data/OBS/RS/YYYY/MM/DD/<station>.<YYYYMMDDHH>.HR_complet.csv` (anonymous OVH S3; mirrored at `https://files.data.gouv.fr/meteofrance/data/OBS/RS/`)
- Pinned: 4,287 files (1,360,721,684 bytes), each by key, size and single-part MD5 ETag in `sources.tsv`, all with LastModified 2026-07
- Licence: Licence Ouverte / Open Licence 2.0 (Etalab), SPDX `etalab-2.0`

The data.gouv.fr API record (`/api/1/datasets/radiosondages-1/`, checked 2026-12-16) belongs to the organization Météo-France and returns `"license": "lov2"`. Its resources are the `files.data.gouv.fr/meteofrance/data/OBS/RS/` tree and per-station keys in the same OVH bucket, so the grant covers exactly the objects this recipe pins. The licence allows reuse, redistribution and commercial use with attribution. The material is operational meteorological observations with no personal data.

## Shape and conversion

Each natural record is one radiosonde ascent. An HR_complet file contains one or more blocks. Each block has a `numer_sta,...` header and value line, then a `p_niv,altitude,t,td,dd,ff,dur_dep,dep_lat,dep_lon` column line and `nb_niv` level rows, optionally followed by a `p_cis` wind-shear block.

- **Block selection.** The main ascent is the block with a real station height (`ht_sta_mer` not `mq`/`999999`) and the most rows. Partial-message blocks start mid-profile, lie on a 1 Pa lattice and often run in reverse time order; they are never used. A file is rejected if any station-level block's `nb_niv` differs from its row count.
- **Conversion.** `p_niv` is parsed as a decimal integer and written in file order as little-endian int32. Empty or `mq` rows would be dropped and counted, but none occurred.
- **Whole-ascent rejection.** An ascent is rejected if it has fewer than 1,000 levels, its first level is below 85,000 Pa, any value is off the 10 Pa lattice, or any value lies outside 0 < p ≤ 110,000.
- **Excluded content.** Altitude, temperature, dew point, wind, drift and wind-shear rows are not emitted, so there are no sibling series.
- **Selection.** All 2022-2025 HR_complet files at the 13 routine high-resolution stations, 00/12 UTC, at least 120,000 bytes, give 30,584 eligible files. The recipe takes 4 per (station, year, month, hour) bucket at evenly spaced day ranks. Mangareva and Rapa are excluded because their profiles have only about 150-350 levels.

Surface pressures exceed 65,535 Pa in every sample. On average 11.6% of values need the 17th bit, ranging from 3.7% to 42.6% per sample. int32 is therefore the honest native width for integer Pa; dividing by 10 to fit u16 would be a local remap.

## Accepted output

- Sources validated: 4,287 (1,360,721,684 bytes)
- Rejected sources: 8 (4 with only a partial-message block, 1 Kerguelen block starting at 35,000 Pa, 1 Cayenne ascent with 980 levels, 2 Tahiti ascents above 110,000 Pa)
- Primary samples: 4,279
- Primary values: 12,626,212
- Primary bytes: 50,504,848
- Minimum sample: 1,044 values
- Median sample: 2,974 values
- Maximum sample: 6,254 values
- Per station: 07110 384, 07145 383, 07510 384, 07645 384, 07761 384, 61980 295, 61998 191, 78897 299, 81405 383, 89642 234, 91592 384, 91925 192, 91938 382
- Per year: 2022 1,082; 2023 1,067; 2024 1,063; 2025 1,067. Per hour: 00Z 2,217; 12Z 2,062
- rs_type: 163 = 2,243; 177 = 2,036
- Missing rows dropped: 0
- Aggregate decoded SHA-256 (samples concatenated in index order): `db30ad4038faf4fdfa955b399a4a9722596044bc2926b6962997240262189df8`

**Known source artifacts.** These are kept as published. 64 samples (1.5%) contain 67 non-physical upward pressure jumps larger than 500 Pa.

- 52 are on the final row. There `p_niv` takes a sentinel-like value (most often 25000, 20000 or 100000 Pa) while temperature, wind, `dur_dep` and drift continue smoothly. The source altitude column is computed from this bad pressure.
- 14 are within the first 20 rows after launch.

Together they are 0.0005% of values. The README's phrase "small pressure increases ... kept as published" understates these cases; this report is the authoritative description.

## Judge checks

- **Mechanics.** `python3 tools/autocollect/gate.py staging/meteofrance_rs_hr_ascent_pressure_pa_i32` passed with no warnings.
- **Reproducibility.** `bash staging/meteofrance_rs_hr_ascent_pressure_pa_i32/verify.sh` succeeded. It re-checked all 4,287 MD5s, re-derived all 4,279 samples byte-exact with the independent parser, and reproduced the 8 rejects and the manifest totals. build.sh and verify.sh contain no network calls.
- **Bytes.** I decoded samples from all stations with `struct`.
  - Ranges: first values 95,210-103,500 Pa, last values a median of 1,100 Pa.
  - Lattice: every value is a multiple of 10. All sample hashes are unique.
  - Steps: 80.9% decreasing, 19.1% zero (mostly above 50 hPa).
  - Gaps: large negative steps are telemetry gaps (e.g. `dur_dep` 562→652 s).
  - Glitches: the 67 upward jumps were traced to raw CSV rows; see above.
- **Raw block structure.** I inspected `07145.2023011312.HR_complet.csv`. The excluded partial block has `ht_sta_mer` 999999 and lies on a 1 Pa lattice. The selected block runs from 99,650 Pa at 0 s to 460 Pa at 6,904 s, on a 2 s cadence.
- **Homogeneity.**
  - In sampled files every station and both sonde types report at a uniform 2 s `dur_dep` cadence.
  - Step distributions for rs_type 163 and 177 are essentially identical: below 500 hPa the modes are -80 to -100 Pa, and above 50 hPa the zero-step share is 58% for type 163 and 62% for type 177.
- **Rights.** I fetched the data.gouv.fr API record myself: `license: lov2`, organization Météo-France, resources on the same bucket. No credentials appear in any script.
- **Novelty.**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no radiosonde family locally, in the registry or downstream. The only related item is the unaccepted 16-bit IGRA2 temperature draft.
  - `novelty.py --url` crashed on an unrelated bracketed URL in an existing manifest, so I grepped `datasets/`, `staging/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` directly instead.
- **Breadth.** The driver's Strict v2 run measured STRONG with empty redundant, sibling, fill and interleave lists.
