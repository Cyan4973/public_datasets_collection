# JPL Global Ionosphere Maps (IONEX_final JPLG) daily VTEC maps, int16

JPL's final Global Ionospheric Maps (GIM V3.0) are global maps of vertical
total electron content (VTEC). JPL runs them as an IGS Ionosphere Associate
Analysis Center; the files are identical to the `jplg*` files in the IGS/CDDIS
archive. Each daily IONEX file holds 13 two-hourly maps (00:00 to 24:00 UT) on
a 71 x 73 grid (87.5N to 87.5S every 2.5 deg, 180W to 180E every 5 deg) for a
450 km single-layer shell. The values are native IONEX integers in 0.1 TECU
(`EXPONENT -1`).

## Scope

- Source: <https://sideshow.jpl.nasa.gov/pub/iono_daily/IONEX_final/yYYYY/JPLGddd0.yyI.gz>
- Years: every day of **2014** (solar maximum of cycle 24), **2019** (solar
  minimum) and **2023** (cycle 25 rising, high activity), which is
  3 x 365 = **1,095 files** (133,028,339 gzip bytes) and no missing days.
- Only the `JPLGddd0.yyI.gz` short names are used. Excluded: the 2023+
  `JPL0OPSFIN_*_GIM.INX.gz` long-name duplicates, and everything in
  `IONEX_rapid/` (JPLH/JPLQ/JPLR).
- **Why 2023 and not 2024.** The scout proposed 2024. A header probe of all
  366 files from 2024 showed that `MAPPING FUNCTION` changes from `NONE` to
  `EXTSLAB (HT0=100KM, HT1=300KM, HT2=600KM, HT3=2000KM)` at 2024 day 063, and
  2025 keeps `EXTSLAB`. That is a processing change, so the recipe keeps only
  the `NONE` generation. All 1,095 pinned files have identical header lines:
  `IONEX VERSION / TYPE`, the program line `GIM V3.0 JPL - GNISD`, `MAPPING
  FUNCTION NONE`, `ELEVATION CUTOFF 10`, `OBSERVABLES USED`, the grid,
  `HGT 450`, `INTERVAL 7200`, 13 maps and `EXPONENT -1`. Only the station
  count and the `# OF SATELLITES` record (absent in 2023) differ.

## Output

- One series, `jpl_gim_vtec_0p1tecu_i16` (primary, `native_numeric`, int16 LE).
- One sample per daily file, `samples/<id>/jpl_gim_vtec_0p1tecu_i16/jplg_YYYY_DDD.i16`,
  shape `[13, 71, 73]` (map epoch, latitude north to south, longitude west to
  east), 67,379 values = 134,758 bytes.
- Expected total: 1,095 samples, 73,780,005 values, 147,560,010 bytes.

## Conversion and policies

- Only the `TEC MAP` blocks are decoded. `RMS MAP` blocks and the header
  `DIFFERENTIAL CODE BIASES` aux section are checked for structure and never
  emitted. RMS is a different quantity, so it is not even a sibling series.
- Values are copied unchanged. The JPL README says **"2 TECU bias added"** to
  IONEX_final, so every stored value includes +20 counts. That bias is kept as
  stored, not removed.
- Map 13 (24:00) has the same epoch as the next day's map 1. Each file is a
  self-contained daily solution, so the file is kept whole and nothing is
  de-duplicated across files. `verify.sh` reports the median mean-absolute
  difference across these day seams.
- The longitude columns at -180 and 180 are both kept, as in the source.
- Missing values: IONEX `9999` means no value. A file with any 9999 TEC entry
  is excluded whole and listed in
  `filtered/<id>/excluded_no_value_files.tsv`. None are expected; the
  manifest is fixed if any appear. Any other structural deviation is fatal.
- Index `min`/`max` come from the stored int16 values.

## Scripts

- `discover.sh` (documentation only): resolves the year listings and runs
  6000-byte range probes for exact size, Last-Modified, ETag and header
  checks. It reproduces `sources.tsv`.
- `download.sh`: fetches the README (content-checked) and the IGS terms PDF
  (SHA-256 pinned). It then fetches the 1,095 files with resumable,
  stall-bounded curl, checks each file's exact size, its SHA-256 (pinned in
  `sources.tsv` from the first full download, 2026-12-15), and `gzip -t`. Finally it runs
  `scripts/ionex.py check-downloads`, a full strict parse of every file, and
  writes `downloads/<id>/realized_checksums.tsv`.
- `build.sh`: parser self-test on synthetic IONEX files (valid and invalid
  inputs), then a strict fixed-width parse that emits the samples and
  `index/<id>/samples.jsonl`.
- `verify.sh`: `scripts/verify_ionex.py` independently re-derives each sample
  with a token/regex parser and compares the bytes exactly. It also checks the
  index fields, sha256, min/max and manifest totals, and rejects negative,
  low-range or few-distinct-value maps and consecutive identical maps.

## License

IGS Data and Product Disclaimer and Terms of Use (2020-08-05): products are
"made openly available for use without restriction", with attribution
requested. The same terms were accepted for `igs_final_satellite_clock_bias_f64`.
Cite JPL GIM (Mannucci et al. 1998, Radio Science 33(3)) and the IGS.

## Caveats

- These are smooth, spline-modelled 2D fields with low dynamic range (realized
  5 to 1,687 counts). A local Strict v2 run at build time returned verdict OK:
  best ratio 3.87 (zl.delta_int), nearest neighbour `tr_train:appl_rh` at
  feature distance 0.281 (threshold 0.15), no sibling clones. The values are
  stored natively and were not remapped.
- Consecutive days are correlated but never duplicated.
