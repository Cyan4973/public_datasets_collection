# DWD CDC daily 1 km soil frost depth grids for Germany (uint8, cm)

Source: DWD Climate Data Center,
<https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/>.
License: CC BY 4.0, from the CDC-wide `Terms_of_use.txt`: "The Creative Commons BY 4.0 -
Licence "CC BY 4.0" apply ... (Status: May 2024)". Attribute DWD.

## What the values are

The product's own documents (PDFs fetched by `download.sh`, text extracted on 2026-12-20)
define it as follows:

- DESCRIPTION (en): "Daily grids of frost depth of uncovered soil at midday". AMBETI
  model at a fixed set of stations, regionalised to 1 x 1 km (Gauss-Krueger 3rd meridian
  strip). "Grid points outside Germany are marked as missing numbers". "Parameters: Values
  are in cm". No quality flags.
- BESCHREIBUNG (de): "Frosteindringtiefe bei unbewachsenem Boden um Mittag ... Die Werte
  sind in cm."
- readme.pdf: "Frost depth in sandy loam (uncovered) in cm", computed for midday, with the
  same 315 stations for the whole period.

Each daily file `grids_germany_daily_frost_depth_YYYYMMDD.asc` is an ESRI ASCII grid with
`ncols 654`, `nrows 866`, `xllcorner 3280414.`, `yllcorner 5237501.`, `cellsize 1000.` and
`NODATA_value -9999`. The cells are integer tokens, fixed width (6 characters) with CRLF line
ends, so each member is 3,400,046 bytes. Two probed grids (2010-01-01, 2026-02-01) each have
205,511 NODATA cells (36.3%) and peak at 21 and 38 cm.

## Subset rule (fixed)

Every daily grid of January and February in 2010-2026: 34 monthly archives, 527 + 480 =
1,007 calendar grids. Days are not selected by frost content (there is no frozen-cell
threshold; near-frost-free grids stay). Exact byte-identical repeats are then dropped: grids
are processed in ascending date order and a grid whose decoded uint8 bytes have the same
sha256 as an already emitted grid gets no sample and no index row. The first occurrence is
kept. This removes 145 repeats and leaves 862 distinct grids (469 January, 393 February):

- 138 copies of the frost-free grid (fixed NODATA mask, every valid cell 0), first seen on
  2011-01-18, which is kept as the one remaining frost-free sample;
- 7 days whose grid repeats the previous day exactly: 2014-02-15 and 2014-02-16 (= 2014-02-14),
  2014-02-21 (= 2014-02-20), 2014-02-23 (= 2014-02-22), 2014-02-28 (= 2014-02-27),
  2018-01-28 (= 2018-01-27), 2021-02-25 (= 2021-02-24).

Each skipped date and the date it repeats are listed in `filtered/<id>/ingest_stats.json`
(`skipped_exact_duplicates`), next to the pre-dedup totals. 202602 is final under the product's "until end of penultimate month" rule: it was
published on 2026-04-01 and the listing now runs to 202611. The 2010-2025 archives were all
recomputed on 2026-01-29.

The pin (`scripts/pinned_files.tsv`) holds the name, exact size and listing time of each
archive. It is produced by `scripts/discover.py` from the directory listing. DWD publishes no
checksums. The sha256 of every archive was taken from the first download (2026-12-20,
`download_inventory.tsv`) and is now pinned. `download.sh` enforces it: on a mismatch it
deletes the file and fails. If the listing drifts (for example
after an annual recompute), `download.sh` refuses to run unless `ALLOW_LISTING_DRIFT=1`.

Fallback: January only (527 calendar grids, at most about 298 MB) under the same calendar rule, in case the
size is ever a problem. It is not needed: the full output is 488 MB, under the 1 GB cap.

## Conversion

`scripts/frost_grid.py` (build side) does the conversion:

1. Read each `.asc` member by name. Each month needs exactly one grid per calendar day.
2. Check the six header lines. Values are compared numerically and must be identical in
   every grid.
3. Split the 866 rows into exactly 654 tokens each.
4. Map `-9999` to 255 and `n` to `n` for integer tokens `0..254`. Any other token is fatal,
   for example `12.5`, `-1`, `255` or `012`.
5. Write the 566,364 bytes row-major in file row order (north to south). There is no
   cropping, tiling or resampling.

One sample per distinct day: `samples/<id>/frost_depth_cm_u8/frost_depth_cm_YYYYMMDD.bin`
(exact repeats skipped as described above). Each index
row carries the date, source member, NODATA count, zero count, maximum depth, top-value share
and sha256. `filtered/<id>/ingest_stats.json` holds the per-grid fill shares and the overall
histogram.

`verify.sh` (`scripts/verify_frost.py`) does not import the build parser. It re-decodes every
grid with a regex tokenizer and `int()`, compares bytes and sha256, and checks the index
fields and the manifest totals. It requires all 1,007 calendar dates to exist in the
archives exactly once, re-derives the kept-date set itself (walk dates in order, keep a date
iff its decoded grid's sha256 was not seen earlier), and fails if the index date set or the
`skipped_exact_duplicates` list in `ingest_stats.json` differs from its own, or if two index
rows or two sample files share a sha256. It rejects constant grids, grids
where one value covers 90% or more, and a series with fewer than 20 distinct depths.

## Expected fill

NODATA is about 36% of every grid, a fixed mask. On mild days nearly every valid cell is 0,
so 0 can reach about 64% of a grid. Fully frost-free days all produce the same grid, so after
exact-repeat removal only the first one remains. No single value reaches 80% of a grid. Overall, 0 and
255 will dominate the histogram. This comes from the subset rule and is intended.

## Self-test (author phase, /tmp)

- Both probed real grids decode identically with the build and the verify parsers.
- Mutations are rejected by both parsers: `12.5`, `-1`, `255`, `012` and a changed
  `cellsize`.
- A synthetic end-to-end run passed: 34 tgz archives of real-grid bodies, 1,007 members.
  Download validation, build (52 s) and verify (105 s) all passed. A one-byte tamper in a
  sample made verify fail.

## Realized output (build phase, 2026-12-20)

- 1,007 samples of 566,364 B each, 570,328,548 B in total. Build 51 s, verify 103 s.
- All 34 archives matched their pinned sizes, and their sha256 values are now pinned.
  Every archive holds exactly one grid per day of its month.
- The NODATA mask is identical in all 1,007 grids. NODATA is 36.29% of every cell.
- Overall histogram: 255 = 36.29%, 0 = 30.62%, 1 cm = 5.15%, 2 cm = 3.20%, then a smooth
  tail. Depths run from 0 to 78 cm, with 79 distinct values. The median grid peaks at 17 cm
  and has 19 distinct values.
- 139 grids are frost-free (only 0 and 255), kept under the fixed calendar rule. In 324
  grids, 0 covers at least 50% of the cells. The largest single-value share in any grid is
  63.71% (0 on a frost-free day), and no grid reaches 80%.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, no fill or interleave
  warnings. The nearest family is `noaa_ndfd_conus_marine_wave_height_decimetre_u8`
  (fdist 0.37, d_bf 0.87, not a clone), then the FMI radar hydrometeor class (0.44). The
  JRC surface-water occurrence and DEA fractional-cover u8 families are in the library but
  outside the 10 nearest (fdist > 0.65). The library has no u8 canopy-height family.

## Realized output (repair cycle 1, 2026-12-20: exact-repeat removal)

The judge found 145 of the 1,007 calendar grids to be byte-identical copies of earlier grids.
The build now drops them (first occurrence kept); download and pinned archives are unchanged.

- 862 samples of 566,364 B each, 488,205,768 B in total (469 January, 393 February).
  Pre-dedup: 1,007 grids, 570,328,548 B.
- Skipped: 145 = 138 copies of the 2011-01-18 frost-free grid + the 7 consecutive-day
  repeats listed under "Subset rule".
- Frost-free grids (only 0 and 255): 139 before, 1 after (2011-01-18). 27 grids with a
  frozen share of valid cells below 1% are kept (no threshold filter).
- Overall histogram of the kept samples: 255 = 36.29%, 0 = 25.09%, 1 cm = 5.99%,
  2 cm = 3.73%, 3 cm = 2.87%, then a smooth tail; depths 0..78 cm (79 distinct values).
- In 179 grids, 0 covers at least 50% of the cells; the largest single-value share is still
  63.71%, and no grid reaches 80%. Median grid: peak 19.5 cm, 21.5 distinct values.
- No two samples share a sha256 (enforced by verify).
