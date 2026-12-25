# MOSAiC Polarstern 10 Hz fast-response ozone float64 development

## Outcome

Accepted `arcticdata_mosaic_polarstern_fast_ozone_chemiluminescence_mixing_ratio_f64`.

The family is the 10 Hz dry-air ozone mole fraction (`o3`, ppb) from the NOAA PSL / CIRES custom fast nitric-oxide/ozone chemiluminescence analyzer on the RV Polarstern bow-tower inlet, Oct 2019 to Sep 2020. It is the first in-situ ozone material in the corpus at any width, and the first fast trace-gas mole-fraction series at 64 bits. The nearest modality is the 32-bit ICOS LI-7200 20 Hz CO2 eddy-covariance raw family.

It is separate from the accepted `arcticdata_mosaic_asfs_metek_sonic_vertical_wind_f64` family: different package, different platform (ASFS ice stations, not the ship), different quantity. The co-located sonic winds in these merged files are deliberately excluded.

## Source and rights

- Source: NSF Arctic Data Center package doi:10.18739/A2NC5SD71 (Blomquist et al., "Trace gas and wind velocities at 10 Hertz from Research Vessel Polarstern bow tower during the MOSAiC Arctic drift campaign, 2019-2020"), product_version 2.0. The `merged_10Hz_turb_ship/` directory holds 7,168 hourly netCDF-classic files.
- License: CC0 1.0. The package EML `intellectualRights` reads "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication." The EML is pinned at 35,408 bytes, SHA-256 `188889f1d46e2d2d00383fef3a0acd396c36c12a3d2d230ea537fe104aa868e3`, and `download.sh` re-checks this sentence, the title and the "ozone (ppb)" abstract wording.
- Access: anonymous HTTP. Each file gets two exact range GETs, the 8 KiB header and the 288,000-byte `o3` block. HTTP 206, an exact Content-Range and the pinned total file size are all required.

## Shape and conversion

- Natural record: one hourly merged file, with fixed dimension `time=36000` (10 Hz × 3600 s).
- Header: parsed with a stdlib netCDF-classic parser (self-tested on a synthetic CDF-1 file at every run). The checks are CDF-1, the `time=36000` dimension, product_version 2.0, the title, a `time_coverage_start` that matches the file name, and the `o3` variable itself (double, vsize 288000, units `ppb`, long_name `mole_fraction_of_ozone_in_dry_air`, the chemiluminescence instrument, missing_value `-99999`). Header length and `o3` offset are pinned per file. Hour-00 files are 8 bytes shorter: 3,749,392 instead of 3,749,400.
- Conversion: `struct.unpack('>36000d')`, drop exactly `-99999.0` and NaN, keep stored order, skip hours under 90% valid, write as little-endian float64. Values are bit-exact to the source.
- Selection: hours are taken evenly in time from the 890 of 2,204 evenly spaced candidates that passed a 640-value window probe. 480 hours were chosen; 2020_09_30_16 (87.7% valid) was then dropped. All 479 `o3`-block SHA-256s are pinned in `hours.tsv` and enforced by `download.sh` and `verify.sh`.
- Excluded: co2 and ch4 (decimal-rounded, float32-representable), dms (mostly fill), the sonic winds and Tson, and the time/calendar helpers.

## Accepted output

- Primary series: `o3_10hz_f64` (float64, little-endian, ieee754, native_numeric)
- Samples: 479 (one per hour, every calendar month from 2019-10 to 2020-09; Oct 2019 has 1 and Jun 2020 has 12 because the analyzer was mostly off)
- Primary values: 16,965,615
- Primary bytes: 135,724,920
- Values per sample: min 33,454, median 35,541, max 35,923
- Fill dropped: 278,385; NaN dropped: 0
- Distinct levels per hour: min 158, median 635, max 2,105
- Lattice step (per-calibration): 0.0040513 / 0.0048577 / 0.0052810 ppb (min / median / max)
- Float32-exact values: 0
- Range download: 479 × 296,192 = 141,875,968 bytes, plus the EML
- Aggregate SHA-256 of the samples, concatenated in index order: `3de36273196b1c21016b13a3e3a23dc322445e08e6a8913a178d3967e2173ee0`
- Strict v2: OK. Own best ratio 7.23 (`zl.tokenize_numeric_sorted`), gap −2.03%. Nearest family `nasa_power_surface_pressure_ps_f64` (fdist 0.114, d_bf 10.5%, c_top3 12.1%) is not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: `verify_ok samples=479 values=16965615 bytes=135724920 months=12 median_values=35541 f32_exact=0`.
- Download reproducibility: the last `download.sh` run used the earlier 480-row `hours.tsv` with unpinned hashes. `download.sh` and its helper scripts are unchanged since that run started; only `hours.tsv` was edited afterwards. The judge replayed the current download validation read-only on the local files: `check-eml`, the `.size` totals against the pinned file sizes, the range lengths, and `o3_tool.py check-hour` with the pinned SHA-256s for all 479 hours. All passed.
- Bytes: the judge decoded samples with `struct`.
  - Every one of the 479 hours fits a single exact affine lattice `offset + k·step`, with max residual 3.5e-12 of a step. There is no interpolation and no mid-hour recalibration.
  - Per-hour means range from 1.4 ppb (spring ozone-depletion events) to 47 ppb; the overall range is 1.08 to 49.3 ppb.
  - The 10 Hz first differences are typically tens of lattice steps. Repeats are 1-2.6% and the mode share is at most 0.84%.
  - Sample digests are unique and no value is float32-exact, so float64 is the native stored width.
- Rights: the judge read the pinned EML locally (SHA-256 matches) and found the CC0 dedication at package level, covering the hourly files. No credentials in any script.
- Novelty: `novelty.py --url` crashes on an existing recipe URL ("Invalid IPv6 URL", a tool bug). The judge substituted a repository grep for `A2NC5SD71`, `winds_gases` and `merged_10Hz_turb`, which matches nothing except this candidate. `--terms` matches only satellite ozone products at 8 bits and a rejected u8 station-ozone recipe. `--type`, `--instrument` and `--archive` each return 0 members.
- Documentation correction: the manifest `deterministic_notes`, the README and `discover.py` say the ≥64-value inlet-lag fill sits at the start of nearly every hour. Measured on the raw `o3` blocks, the last 64 values are all fill in 392 of 479 hours and the first 64 in only 84. The fill is mostly trailing. This does not change the missing-value policy (exact `-99999` dropped wherever it occurs) or any emitted byte. Likewise, the manifest step range "0.0041-0.0066 ppb on the probe hours" is wider than the realized 0.00405-0.00528 ppb.
