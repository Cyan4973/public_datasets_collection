# NuSTAR FPMA cleaned-event PRIOR live time and TIME, float64: development report

## Outcome

Accepted `heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64`. It holds two native float64 per-event columns from NuSTAR focal-plane-module-A, science-mode (01) cleaned event lists in the HEASARC NuSTAR archive:

- `nustar_fpma_cleaned_event_prior_livetime_f64`: `EVENTS/PRIOR`, the detector live time elapsed since the previous trigger, in seconds. This is the main series. On-board triggers that ground screening later removed still count, so PRIOR ≤ ΔTIME for every row.
- `nustar_fpma_cleaned_event_time_met_f64`: `EVENTS/TIME`, the photon arrival time in seconds of NuSTAR mission elapsed time, from the onboard clock (CLOCKAPP=F).

This family is distinct from the accepted `heasarc_nustar_mast_aspect_metrology_f64`, which decodes the separate `nu<obsid>_mast.fits` product. It is also distinct from `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`: that family stores IXPE per-trigger live time as 32-bit integer microseconds from unscreened Level-1 data. Here the values are float64 seconds on NuSTAR's 1/14,745,600 s clock lattice, taken from screened events. TIME is new content in the photon-arrival-time modality, alongside the Fermi GBM TTE and Swift XRT frame-time float64 families.

## Source and rights

- Source: HEASARC NuSTAR archive, `https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs/<obsid[1:3]>/<obsid[0]>/<obsid>/event_cl/nu<obsid>A01_cl.evt.gz`, anonymous HTTPS.
- Selection (`discover.sh`, author phase):
  - Population: HEASARC TAP `numaster` rows with software_version `Hea_12Mar2025_V6.35_nustardas_11Mar25_v2.1.5`, status `archived` and mode `SCIENCE`: 538 observations, 2025-03-19 to 2026-08-15.
  - Eligible: 356 files with NAXIS2 ≥ 1,000 (64 fail) and ≤ 50,000,000 bytes gzip (118 bright sources fail; they are excluded whole, never truncated).
  - Kept: 139 files evenly spaced in start-time order, the smallest such set reaching 150 MB of primary output.
- Pins: `sources.tsv` pins each file's size, ETag, Last-Modified, NAXIS1/NAXIS2, EVENTS data offset, column offsets, TSTART/TSTOP, EXPOSURE, DEADC, EVENTS CHECKSUM/DATASUM, SOFTVER and CALDBVER. `download.sh` checks the gzip CRC, the FITS CHECKSUM of every HDU, the recomputed EVENTS DATASUM, the regime keywords and the payload policy, and records a SHA-256 per file. Build and verify enforce those hashes.
- Download: 2,142,928,165 gzip bytes in 139 files.
- License: CC0 1.0 through the NASA SMD science data license. Data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." `download.sh` fetches the page and asserts this sentence on every run. The HEASARC data policy adds "HEASARC materials are all available freely for your use." The file headers carry no restrictive notice.

## Shape and conversion

- Natural record: one observation's `nu<obsid>A01_cl.evt` EVENTS table. Each sample is the complete column in table (time) order.
- Decode: gzip, then walk the FITS HDUs to `EXTNAME=EVENTS`. TIME and PRIOR are located by TTYPE and must be unique `1D` columns in `s` with no TZERO/TSCAL/TNULL, and the TFORM widths must sum to NAXIS1. The big-endian doubles are byte-swapped to little-endian with no arithmetic.
- Missing values: neither column has a null convention. The following are fatal in download, build and verify: non-finite values, negative PRIOR, decreasing TIME, TIME outside [TSTART, TSTOP], constant samples, any single value covering ≥ 80% of a sample, and any mismatch in version or pin. Nothing is filtered or imputed.
- Width: TIME needs float64 (sub-millisecond spacing on an offset of about 5e8 s). PRIOR is integer clock ticks × 1/14,745,600 s (14,745,600 = 2^16 × 225), archived as a FITS double. The repeating 1/225 mantissa uses all the significand bits, and only 0.44% of values are float32-exact. The recipe copies the archived representation; it does not widen anything.

## Accepted output

- Files / samples: 139 per series, 278 primary samples, 108 distinct targets.
- Values per series: 10,281,615. Bytes per series: 82,252,920. Primary total: 164,505,840 bytes.
- Sample size: minimum 2,097, median 46,833, maximum 241,782 values.
- Count rates: 0.71 to 515.5 events per exposure-second, median 1.04 (7 files above 10 cps, 3 above 200 cps).
- PRIOR: global 3.00e-5 to 1.137 s, 0 zeros. Per-file median 0.0013 to 0.075 s, median 0.060 s.
- TIME: MET about 4.80e8 to 5.07e8 s, strictly increasing within each file.
- Strict v2: OK for both series.
  - PRIOR: best_bf 2.18 (`zl.tokenize_numeric_sorted`), gap +4.54%. Nearest is `binance_spot_1m_klines_2024_q1:base_volume` at fdist 0.055, d_bf 30%, c_top3 12.9% (not a clone).
  - TIME: best_bf 2.47 (`zl.delta_int`), gap −1.5%. Nearest is `gmn_meteor_trajectory_orbit_summary_f64:beg_julian_date_tdt_f64` at fdist 0.188 (not a clone).
  - No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings. 278 samples, 20,563,230 values, 164,505,840 bytes, median 46,833, width 64.
- `bash verify.sh` (my own run): exit 0 in 32 s. Its independent FITS reader re-decoded all 139 files and matched the stored bytes, index min/max, stats and manifest totals.
- `build.sh` reads only local files: `sources.tsv`, `download_plan.tsv` and `evt/*.gz`, after a synthetic-FITS self-test. No network.
- Bytes, checked with `struct` on 5 PRIOR and 4 TIME samples across the selection, including the 515 cps file:
  - PRIOR × 14,745,600 is an exact integer for every value checked: 443 to 16.6M ticks, at most 24 bits.
  - PRIOR ≤ TIME[i] − TIME[i−1] for 100% of rows.
  - TIME has no zero gaps and a minimum Δt of about 2 ms (dead time).
  - No fill, sentinel or zero values.
  - The header confirms `TTYPE2='PRIOR'` "Elapsed Livetime Since Prior Event - seconds", `TFORM 1D`.
- Rights: I read the saved NASA SMD license page and confirmed the CC0 sentence. No credentials appear in any script, and no PI or observer names are emitted.
- Novelty:
  - `novelty.py --terms` and manifest greps for `FTP/nustar` find only the mast-aspect family, which uses a different file.
  - `--type photon_event_livetime_interval` finds only the IXPE int32 family.
  - Nothing turned up downstream.
  - Labelled `new_content_same_modality`.
- Housekeeping: a regenerated `scripts/__pycache__` (because `python3 -I` ignores PYTHONDONTWRITEBYTECODE) is covered by `.gitignore` (`__pycache__`) and will not be committed.
