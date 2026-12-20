# NOAA NDBC historical ADCP current speed (0.1 cm/s) uint16 development

## Outcome

Accepted `noaa_ndbc_adcp_current_speed_tenth_cms_u16` after two repair cycles.

The family holds horizontal ocean current speed per ADCP depth bin, as published by the NOAA National Data Buoy Center in its historical `adcp/` archive. Each value is stored as the exact integer number of tenths of cm/s. The recipe keeps one instrument class: fine-bin profilers on Atlantic and Gulf shelf buoys, Great Lakes buoys and a few coastal stations.

The family differs from the existing 16-bit ADCP material, `zenodo_adcp_pd0_i16` locally and `adcp_earth_velocity_i16` downstream. Those hold signed earth-frame velocity components in mm/s from one San Francisco Bay deployment. This recipe holds NDBC's published unsigned speed magnitude across 38 stations and 24 years. It is new content in a known modality, not a new modality.

## Source and rights

- Source: <https://www.ndbc.noaa.gov/data/historical/adcp/>, all 771 `<station>a<year>.txt.gz` files listed on 2026-12-20 (167 stations, 1994-2025).
- Download: 299,090,182 bytes.
- Pinning: name, exact size and Last-Modified in `scripts/pinned_files_adcp.tsv`; sha256 for the 17 probe files. A SHA256SUMS file is written for all downloaded files.
- Format reference: <https://www.ndbc.noaa.gov/faq/measdes.shtml> ("Ocean Current Data": DEPnn m, DIRnn degT, SPDnn cm/s).
- License: U.S. Government public domain (17 U.S.C. 105).
  - NDBC's disclaimer redirects to the NWS disclaimer. That page states the information "are in the public domain, unless specifically noted otherwise" and may be used for any lawful purpose, provided you do not claim it as your own, imply endorsement, or present altered data as official.
  - This is the same basis as the accepted `noaa_ndbc_stdmet_historical`, `noaa_ndbc_wave_spectral_density_f64` and `noaa_ndbc_swdir_wave_direction_alpha1_u16` recipes.
- No personal data and no credentials.

## Shape and conversion

- **Natural record:** one station-year file.
- **Sample order:** each sample holds every kept SPD value of the file, time-major (profile rows in file order) and bin-minor (bins in row order).
- **Bins per row:** taken from the row length, `(tokens - ntime) / 3`, never from the header.
- **Conversion:** `N.d` → `int(N)*10 + d`, exact with no float rounding, written as little-endian uint16.
- **Missing values:** SPD `999`, `999.0` and `MM` are dropped per value (1,184,575 slots).
- **Point-meter rows:** single-triplet rows are single-depth point current meters, not profiles, and are dropped whole (15,792 rows inside 15 emitted files).
- **Auxiliary series:** `adcp_bin_depth_dm_u16` holds the bin depth of each kept speed, for alignment only.

Whole-file exclusions (558 files):

| Reason | Files | What it catches |
|---|---|---|
| `point_meter` | 413 | no profile rows |
| `coarse_bins` | 90 | long-range 8-48 m-bin ADCPs (46xxx Pacific, deep Gulf platforms, ssbn7) |
| `coarse_lattice` | 16 | whole cm/s only |
| `speed_token` | 15 | one SPD above 6553.5 |
| `component_lattice` | 9 | every speed equals round(10·√(a²+b²)) for integer cm/s components a, b (42013a2008-2013, 42021a2008-2010) |
| `header` | 8 | header-less 2008 files |
| `short_record` | 5 | fewer than 1,000 valid speeds |
| `triplet` | 2 | negative DEP |

Realized bin spacings are 5-40 dm for kept files and 80-480 dm for excluded ones, with no station on both sides.

## Accepted output

- Primary series: `adcp_current_speed_fine_bins_tenth_cms_u16`, uint16 little-endian.
- Samples: 213 from 38 stations, years 2002-2025.

| Station group | Files | Primary MB |
|---|---|---|
| 45xxx Great Lakes | 70 | 35.10 |
| 41xxx Atlantic | 65 | 22.75 |
| 42xxx Gulf shelf | 64 | 22.85 |
| 44xxx | 7 | 0.27 |
| 46027 / 46107 | 4 | 0.20 |
| mbla1 | 3 | 0.06 |

- Primary values: 40,605,065.
- Primary bytes: 81,210,130. The auxiliary series has the same size.
- Sample size: minimum 2,768, median 135,753, maximum 1,442,689 values.
- Range: 0 to 64000 tenths (6400.0 cm/s published spike). 12.55% of values exceed 255.
- Auxiliary depth range: 1.0-98.0 m, none missing.
- Aggregate SHA-256 over the primary samples in sorted order: `863f409d6b99c4d35fea046aff159eab6740ed985f9dbda06eae427e130a109b`.
- Strict v2: **OK**.
  - Own ratio 2.193, top op `zl.delta_int`, gap -4.16%.
  - Nearest: `tr_ood:census_pums_person_weight_u16` (fdist 0.141, d_bf 0.047, c_top3 0.047, gap -0.85%). It is not a clone only because the gaps differ by 3.31 pp against a 3.0 pp threshold. The margin is thin.
  - Next nearest: `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16` (fdist 0.255).

## Known characteristics (not disclosed in the recipe README)

All of these are as NDBC published them and were kept unedited, as in the `rwth_isea_home_storage_battery_voltage_f32` precedent.

- **Publication-grid duplicates.** 2,956,106 values (7.28%) are exact copies of the previous profile row.
  - Cause: from 2021, NDBC publishes 45175 and 45023 (and 45014a2021) on a 5-minute grid where every :05/:15/:25… row repeats the preceding 10-minute ensemble.
  - Within 45175a2021-2024 and 45023a2021-2024, 33-54% of values are duplicates. Elsewhere duplicates are near zero.
- **Frozen runs.** 242,033 values (0.60%) are in runs of 3 or more identical profile rows. The longest are 4,382 rows (45175a2021), 2,748 rows (45023a2018), 2,062 rows (45023a2016) and 1,568 rows (45026a2012).
- **One corrupt source file.** 45161a2013 (2,768 values, 5.5 KB, 0.007% of values) is misframed. Its "speeds" include 2013.0/2013.8 (the year), a stuck 0.1 in several bins, and an 8-bin periodic DIR 45/90/360 pattern. It is non-physical, but it is NDBC's published file.
- **Fault spikes (documented in the README).** 4634.1 cm/s ×226 in 42013a2016, 799.9 cm/s ×73 in 45026a2011/2012, and 560 values above 500 cm/s in 11 files.
- **Degenerate direction field (not emitted).** 45165a2016 publishes DIR only as 0 or 360. Its speeds are on the normal lattice and match the other 45165 years.
- **Whole-file speed_token drops.** One SPD above 6553.5 drops the whole station-year (15 files, 9 of them 45026). This loses some Great Lakes material but is deterministic and documented.

Suggested follow-ups, all non-blocking:

- Document the duplication and frozen runs in the README.
- Consider excluding 45161a2013.
- Consider whether a future revision should drop consecutive verbatim-duplicate rows as a publication artifact.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/noaa_ndbc_adcp_current_speed_tenth_cms_u16`: PASS, no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself. It exited 0 in 83 s with `samples=213 stations=38 excluded=558 primary_bytes=81210130 median_values=135753`.
  - The verifier re-parses all 771 files with an independent parser.
  - It compares every sample byte for byte and checks every exclusion reason, the index fields and the manifest totals.
- **Locality and safety:** `build.sh` and both Python scripts read only `.data/downloads`. There is no network code and there are no credentials. The download log shows `files=771 bytes=299090182 headerless=8`.
- **Bytes:** I decoded all 213 primary samples with `struct` and checked:
  - Tenths-digit distribution: uniform, 0.0996-0.1007.
  - Per-file nonzero-tenth share: 0.83-0.93, except 45161a2013 at 0.61.
  - Global value histogram: the most common value is 0.59%.
  - High-byte distribution: 0-250.
  - Per-file entropy and mode share.
  - Auxiliary depth alignment and ranges, on 11 spaced files.
- **Raw-text scans:** I scanned the raw text of all 213 emitted files for direction quantization, year-valued speeds, per-bin median ratios, stuck bins, consecutive duplicate rows and frozen runs. That scan produced the findings above.
  - Timestamp analysis confirmed the 5-minute sample-and-hold pattern.
  - Strict v2's 12-file and 6-file picks contain none of the duplicate-heavy files.
- **Lattice rule:** I brute-forced round(10·√(a²+b²)) for a, b < 330. Both the build and the verify implementations agree with it for every v ≤ 3000. The rule covers 42.6% of codes in 0-10.0 cm/s.
- **Scope:** I recomputed from the index the 213 samples, 38 stations, 2002-2025, the per-group file and byte counts, the point rows (15 files) and the missing slots. All match the manifest and README.
- **Rights:** curl to the NDBC disclaimer follows a redirect to nws.noaa.gov and gets 403. WebFetch of <https://www.weather.gov/disclaimer> confirmed the public-domain sentence. `measdes.shtml` confirms the SPD field and unit.
- **Novelty:** `novelty.py --terms historical/adcp "current speed" "ocean current" SPD01 "ndbc adcp"` found no other recipe, registry row or downstream match. `--terms adcp` found only the Zenodo ADCP families. `--type adcp_current_velocity` lists only `zenodo_adcp_pd0_i16`.
  - Note: `novelty.py --url` crashes on an unrelated corpus URL (`ValueError: Invalid IPv6 URL`). That is a tooling bug to fix separately.
