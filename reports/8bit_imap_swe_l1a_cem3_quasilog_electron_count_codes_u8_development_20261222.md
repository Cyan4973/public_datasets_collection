# IMAP SWE L1A CEM-3 quasi-log electron count codes uint8 development

## Outcome

Accepted `imap_swe_l1a_cem3_quasilog_electron_count_codes_u8`. The recipe collects the native onboard-compressed electron count codes of SWE (Solar Wind Electron analyzer, LANL) on NASA's IMAP at L1. SWE is a spinning electrostatic analyzer with 7 channel electron multipliers (CEMs). Each quarter cycle (one ~15 s spin) it takes 180 measurements per CEM (energy step × spin sector) and compresses each count onboard to an 8-bit quasi-logarithmic code. The recipe keeps CEM 3 only, values unchanged, one UTC day per sample.

This is the first SWE family and the first solar-wind electron analyzer family in the corpus. It is new content in a known modality: 8-bit quasi-log space-plasma count codes already exist as FAST EESA/IESA, and onboard quasi-log codes as POES MEPED, RHESSI, Polar VIS and DE-1 SAI. The byte regime differs, a 12-periodic sweep oscillation, and Strict v2 measures it as non-redundant.

## Source and rights

- Source: IMAP Science Data Center query API, `https://api.imap-mission.com/query?instrument=swe&data_level=l1a&descriptor=sci`. On 2026-12-22 it listed 372 released files over 369 days, 2025-10-21..2026-10-31. Files are fetched through `/download/<file_path>`, which redirects (302) to a presigned public S3 URL.
- Pinned set: 62 files, the highest v001 minor version per day, every 6th day starting at index 1 (2025-10-22..2026-10-30, content-blind). They total 888,247,593 bytes. Size, S3 ETag (MD5) and Last-Modified are pinned in `sources.tsv` (SHA-256 `d514470e…`), and download.sh records each file's SHA-256.
- License: CC0-1.0 under the NASA Science Data license for NASA-led missions: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations … are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - IMAP is a NASA STP mission (in-file `Project`).
  - The in-file `Rules_of_use` ("publicly released and citable") and `Acknowledgement` are pinned; the latter is an attribution courtesy.
  - A SPASE IMAP record lists CC0-1.0.
  - This is the same basis as the 5 accepted IMAP recipes.

## Shape and conversion

- Natural record: one L1A `sci` CDF per UTC day, ~5,600–5,700 quarter-cycle records.
- Variable: `raw_science_data`, CDF_UINT1 `[180 spin_sector, 7 cem_id]` per record, row-major with CEM fastest. The sample is bytes `r*1260 + s*7 + 3` for each kept record r and s = 0..179.
- Native width: SWE compresses counts onboard to 8-bit codes. The companion `science_data` (INT8, decompressed counts) is a one-to-one ground lookup: identity for 0..32, then 33→34, 64→131, 128→1039, 192→5247, 255→65535. Code 0 decodes to 0 counts, so FILLVAL 0 is a template default and zeros are data.
- Record policy (first matching reason, counted):
  - `esa_table_num != 0`;
  - `stim_enabled != 0`;
  - `cem_nominal_only != 1`;
  - spin validity or source not nominal;
  - threshold, settle or acquisition config off nominal.
  - Records with `repoint_warning` (21,136) and `high_count` (0) are kept and counted.
- Day policy:
  - at least 500 records and at least 50% kept;
  - `cem3_degenerate`: drop the day if the CEM-3 stream has fewer than 50 distinct codes, one code above 50%, max below 100, or mean below 10. This targets a CEM-3 response collapse in 2026-01/02 under nominal recorded configuration.

## Accepted output

- Pinned days: 62. Samples: 56.
- Day drops: 6, all `cem3_degenerate`: 20260127, 0202, 0208, 0214, 0220 and 0226, every pinned day in that window. Their CEM-3 mean codes were 17.1, 5.2, 1.8, 1.8, 2.2 and 11.1.
- Record drops in kept days: 190 `esa_table_not_0` (on 8 days); the other reasons never fired. 314,583 of 314,773 records were kept.
- Primary values = bytes: 56,624,940.
- Sample size: minimum 931,860, median 1,010,700, maximum 1,026,000 values.
- Per sample: max 114–220, 106–221 distinct codes, zeros 9–38%, code 255 never occurs. Per-day mean code is 15.0–98.8. Pooled zero share is 23.7%.
- Strict v2: OK.
  - best_bf 1.51 (`zl.field_lz`), gap -3.05%, mode share 0.26.
  - Nearest: `spdf_isis2_topside_ionogram_amplitude_u8` (fdist 0.324, d_bf 0.129, c_top3 0.223, not a clone).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- CEM 3 is the least stable of the 7 detectors. I confirmed from all 62 source files that its mean code relative to CEM 4 went 0.95 (Oct 2025) → 0.15–0.47 (Nov–Jan) → 0.02–0.11 (Feb) → 0.22–0.29 (Mar–Apr) → 0.40–0.54 (May–Oct). threshold_dac (3500) and stim_cfg_reg (79) are nominal throughout. The kept days carry this slow gain drift uncorrected.
- The `cem3_degenerate` cut is somewhat arbitrary at the two edge days. 20260127 (mean 17.1, max 94) is dropped, while 20251215 (mean 15.0, max 114) is kept. The core collapse days (mean ~2) form a near-silent regime and are clearly excluded. There is precedent for content-based degenerate-day drops in `rhessi_obssumm_compressed_count_rate_codes_u8` and `imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8`.
- CEM 4 or 5 would have been a steadier representative, but the dataset id is pinned to CEM 3.
- Documentation nits, harmless:
  - The `discover.sh` header comment says "every 3rd day"; `discover.py` uses STRIDE 6.
  - The module docstrings of `swe_cem3.py` and `verify_samples.py` list only the record-count day rule; the code also applies `cem3_degenerate`.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run myself, exit 0. The selftest passed. The independent MiniCDF walker re-derived all 56 samples byte for byte and matched the 6 day drops and 190 record drops.
- download.sh would succeed if re-run. download.sh and sources.tsv predate the download run; swe_cem3.py was edited afterwards, so I re-ran its current `md5` and `validate` on all 62 files:
  - every MD5 matches its pinned ETag;
  - 56 files return 0 and the 6 anomaly days return 2, which download.sh keeps.
  - The download log shows license, SPASE and query checks ok, and 62/62 files.
- Layout: on 20260415, CEM3 vs CEM4 correlation is 0.895 under the claimed `[180][7]` layout and 0.381 under `[7][180]`. Lag-12 autocorrelation of the CEM-3 stream is 0.983.
- Compression law: raw→science_data is one-to-one, with zero multi-valued codes, on 20251022 and 20260415. The table is identical on both days.
- Anomaly: per-CEM daily means computed from all 62 CDFs reproduce the builder's narrative. CEMs 4–6 stay at mean codes ~90–125, and the recorded config is nominal on every day.
- Bytes: all samples are whole 180-value records with distinct heads, and 20260503 has 5,615 unique records out of 5,615. Lag-12 autocorrelation is 0.93–0.99 and xz ratio 1.6–2.1; nothing is degenerate.
- Rights: I opened the downloaded NASA license page (CC0 sentence present) and the SPASE record (CC0-1.0 link). No credentials in any script. build.sh and verify.sh use no network.
- Novelty:
  - `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` find no SWE family. Same-type families are FAST EESA/IESA u8 and CAPS ELS u16.
  - A grep of manifests for `api.imap-mission.com` finds only the 5 accepted IMAP recipes (other instruments).
  - `novelty.py --url` crashes on a malformed stored URL in another recipe (Invalid IPv6 URL), a tool bug and not a property of this candidate.
