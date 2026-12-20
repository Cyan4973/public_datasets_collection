# DWD CDC daily soil frost-depth grid uint8 development

## Outcome

Accepted `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` after one repair cycle.

The family holds the daily frost penetration depth of uncovered sandy-loam soil at midday, as published by the DWD Climate Data Center:
- DWD runs the AMBETI soil-plant-atmosphere model at a fixed set of about 280-315 stations.
- It regionalises the result to a 1 km Gauss-Krueger grid over Germany by regional multiple linear regression plus triangulation of the station residuals.
- No frost-depth field existed in the local or downstream corpus at any width.

The cycle-1 repair removed exact byte-identical repeats. All 139 frost-free days were the same file (the fixed NODATA mask plus zeros), and 7 days repeated the previous day exactly.

## Source and rights

- **Source:** `https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/`. It holds one gzip tar per month, with daily ESRI ASCII grids inside.
- **Pinned subset:** the 34 January and February archives of 2010-2026, 59,999,757 bytes. Name, exact size, listing time and sha256 of each are pinned in `scripts/pinned_files.tsv`.
- **Versions:** the 2010-2025 archives date from the 2026-01-29 block recompute. 202601 was published on 2026-03-01 and 202602 on 2026-04-01.
- **License:** CC BY 4.0, from the CDC-wide `Terms_of_use.txt` (sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`): "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply ... Status: May 2024". It covers `climate_environment/CDC/`, including `grids_germany`.
- **Unit:** the product DESCRIPTION PDF (sha256 `aab3eecd...`) states "Parameters: Values are in cm" and "Grid points outside Germany are marked as missing numbers". The BESCHREIBUNG and readme PDFs agree.

## Shape and conversion

Each natural record is one daily grid file, `grids_germany_daily_frost_depth_YYYYMMDD.asc`:
- The 6-line header is fixed: ncols 654, nrows 866, xllcorner 3280414, yllcorner 5237501, cellsize 1000, NODATA -9999.
- The body has 866 rows of 654 integer tokens.

Conversion:
- Each cell is stored unchanged as one uint8. The only remap is the sentinel -9999 -> 255.
- Any token other than -9999 or a plain integer 0..254 is fatal.
- There is no cropping, tiling or resampling. Rows stay in file order (north to south).

Subset rule:
- The base is a fixed calendar rule: every January and February day of 2010-2026, 1,007 calendar grids.
- Grids are walked in ascending date order. A grid whose decoded bytes have the same sha256 as an earlier emitted grid is skipped, and the first occurrence is kept.
- `filtered/<id>/ingest_stats.json` records each skipped date with the date it repeats.
- No threshold filter is applied, so near-frost-free days stay.

## Accepted output

- **Calendar grids:** 1,007, from 34 archives.
- **Exact repeats skipped:** 145.
  - 138 copies of the frost-free grid first seen on 2011-01-18.
  - 7 consecutive-day repeats: 2014-02-15, 2014-02-16, 2014-02-21, 2014-02-23, 2014-02-28, 2018-01-28 and 2021-02-25.
- **Primary samples:** 862 (469 January, 393 February), 36-59 per year over 2010-2026.
- **Sample size:** 566,364 values (866 x 654) in every sample.
- **Primary values and bytes:** 488,205,768.
- **Value range:** 0..78 cm (79 distinct depths), plus 255 for NODATA.
- **Overall histogram:** 255 = 36.29% (fixed mask), 0 = 25.09%, 1 cm = 5.99%, 2 cm = 3.73%, 3 cm = 2.87%, then a smooth tail.
- **Largest single-value share in a grid:** 63.71%. No grid reaches 80%, and 1 frost-free grid remains.
- **Strict v2:** OK. best_bf 21.82, top op `zl.delta_int`, gap_pct -6.93, mode_share 0.514.
  - The nearest family is `noaa_ndfd_conus_marine_wave_height_decimetre_u8` (fdist 0.208, d_bf 0.78, c_top3 0.78, not a clone).
  - The next is `srsp_scotland_phase1_lidar_scan_angle_i8` (fdist 0.40).
  - No redundant, sibling, fill or interleave warnings.

Caveats:
- This is a modelled and regionalised field, not a direct measurement.
- A future DWD recompute of the archives would trip the listing-drift and sha256 guards in `download.sh`.

## Judge checks

- **`gate.py`:** PASS, no warnings.
- **`verify.sh`:** re-run by the judge, OK in 102 s. It reported 1,007 calendar dates, 145 skipped, 862 kept, NODATA share 0.3629 and zero share 0.2509.
- **Build is local only:** `build.sh` re-checks the archive sha256 values, then runs `build_frost.py` on the local tarballs. A grep found no network calls in the build or verify scripts. `verify_frost.py` does not import the build parser.
- **Independent decode:** a stdlib decode of the raw `20120207.asc` text equals the sample byte for byte. The raw header and the CRLF fixed-width tokens are as documented.
- **Bytes across samples:**
  - The full NODATA mask (205,511 cells) is identical in all 862 samples, and no two samples share a sha256.
  - Consecutive kept grids differ in a median 52% of valid cells.
  - The 63-78 cm maxima occur only on 2012-02-07..29 (the February 2012 cold wave). They cluster in eastern Germany, with a smooth histogram tail.
- **Residual near-duplicates:**
  - 26 grids (3%) differ from the frost-free grid in under 1% of valid cells. 2013-01-10 differs in 1 cell and 2022-02-05 in 2.
  - Four consecutive kept pairs differ in under 0.1% of valid cells.
  - These are distinct natural mild-winter days. The cycle-1 judge explicitly kept them, and they are too small a share to matter after downstream sub-sampling.
- **Rights:** the local `Terms_of_use.txt` text and hash were checked, and the DESCRIPTION PDF was read for the unit and NODATA semantics. A grep of the recipe found no credentials, and the data contains no personal data.
- **Novelty:** checked with a /tmp copy of `novelty.py`. The repository's copy crashes on an unrelated malformed URL in another manifest; the copy adds a try/except around `urlparse`.
  - The frost-depth terms match nothing outside this candidate.
  - The URL overlap is only the shared DWD host and terms file. The other DWD u8 families are hourly station records (sunshine, cloud okta, present weather) or the WBI station CSV.
  - The breadth keys return 0 matches.
  - Labelled `new_quantity`.
