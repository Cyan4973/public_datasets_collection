# NREL Nevada Solar One parabolic-trough row-1 drive torque (20 Hz, float64)

Drive torque moment `R1_DO_Torque` (kN·m) of the outermost instrumented parabolic
trough row at the Nevada Solar One concentrating-solar-power plant. It is
measured at 20 Hz by a strain-gage full torque bridge on the drive-shaft hub
south of the drive actuator. NREL field-calibrated the bridge (low-wind
tilt-bin offsets and a calibration pull) and rounded the values to 0.001 kN·m.
The signal combines the gravity and tracking load of the rotating collector
with turbulent wind loading. Sign convention: right-hand positive about the
trough pivot axis.

- Source: NREL / OEDI submission 5938, DOI 10.25984/2001061, public anonymous
  bucket `oedi-data-lake`, prefix `NSO/loads_20Hz/`.
- Documentation: <https://github.com/openEDI/documentation/blob/main/NSO.md>
  and the data descriptor Egerer et al., *Sci Data* 11, 98 (2024),
  doi:10.1038/s41597-023-02896-4. Table 6 lists `RZ_DO_Torque`, symbol M_y,
  "Torque moment at DO", unit kN m. Table 5 lists Vishay LEA-06-W125F-350/3R
  strain gages.
- License: CC BY 4.0. The data.gov catalog entry for DOI 10.25984/2001061 lists
  `https://creativecommons.org/licenses/by/4.0/`, and `download.sh` re-checks
  this on every run. The Sci Data article is also CC BY 4.0.

## Scope and selection

The loads campaign has 150 daily `Loads_20Hz` keys between 2022-11-19 and
2023-06-12. Of these, 135 are complete `00h_to_<next day>_00h` days. The
others are partial-hour fragments around DAQ outages, such as
`2022-11-19_02h` and `2023-03-10_00h_to_19h`, and are excluded.

The recipe takes every third complete day in chronological order, starting with
the first. This gives 45 days, from 2022-11-20 to 2023-06-09. The rule never
looks at content. All 45 days are pinned in `days.tsv` with:

- key, size and S3 ETag
- footer length, column-chunk offset and length
- row count
- the writer's own null_count, min and max statistics for the column

The full daily files are 140–220 MB each (23.4 GB for the prefix). The recipe
never fetches them. `download.sh` makes two HTTP range requests per day, for
the exact footer and the exact `R1_DO_Torque` column chunk (1.95–3.0 MB). The
total download is about 117 MB.

Realized output: 45 samples, 77,618,512 values, 620,948,096 bytes. The median
sample is 1,726,588 values (13.8 MB). The overall range is −9.05 to
+8.78 kN·m, and each day has 2,000–5,500 distinct values.

## Homogeneity

The output is one series: one sensor (the row-1 drive torque bridge), one unit,
one 0.001 lattice, one 20 Hz cadence and one writer (parquet-cpp-arrow 11.0.0).
Rows R2 and R4 have identical torque bridges, so they would be sibling clones;
they are deliberately left out. So are the bending, tilt, displacement,
acceleration, anemometer and load-coefficient columns.

## Conversion

`scripts/nso_pq.py` is a pure-stdlib Parquet reader. It contains:

- a thrift-compact reader
- a raw snappy decoder
- a linear-time RLE/bit-packed hybrid decoder
- support for the PLAIN dictionary page and for RLE_DICTIONARY/PLAIN data pages
  (v1 and v2) of a flat DOUBLE column

The thrift and snappy parts follow the accepted recipe
`hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64/scripts/minipq.py`.

Each sample holds the stored float64 bit patterns, in stored order, without
arithmetic and without a float32 round trip. Both +0.0 and −0.0 occur and are
kept as stored.

- **Missing values:** Parquet nulls are NREL's NaN gaps, between 10 and 5,763
  per selected day, mostly 1–5-sample dropouts. They are dropped, along with
  any NaN doubles. Infinite values are fatal. A sample is therefore a day's
  valid readings, not a uniform 20 Hz grid.
- **Degenerate days:** a day that is all-null, constant, has fewer than 100
  distinct values, or is filled ≥80 % by one value fails the recipe. It is
  never silently swapped for another day.

## Scripts

- `download.sh` does the following, in order:
  1. Checks the license page.
  2. Lists the S3 prefix and checks every pinned key's size and ETag.
  3. Range-fetches the footer and column chunk for each day, requiring HTTP 206
     and the exact byte counts. `--max-filesize` stops a server that ignores
     Range.
  4. Decodes each day and checks it against the pinned footer metadata and the
     writer's null_count/min/max statistics.
  5. Records SHA-256 checksums in `chunks/<day>.ok.json` and
     `meta/download_summary.json`.

  Re-runs skip days whose recorded checksums still match.
- `build.sh` runs the synthetic decoder self-test, decodes the local chunks and
  writes `samples/<id>/r1_do_torque_knm_f64/<day>.bin` and
  `index/<id>/samples.jsonl`.
- `verify.sh` re-runs the self-test, then re-decodes every chunk and
  byte-compares it with the sample. It also checks:
  - kept count = rows − nulls − NaN
  - sample min/max equal the parquet writer's statistics
  - the 0.001 lattice, finiteness, distinctness and fill
  - index fields and SHA-256
  - manifest `sample_count` and `total_size_bytes`
- `scripts/selftest_nso_pq.py` builds synthetic column chunks with
  independently written encoders: thrift writer, snappy encoder using every
  element kind, RLE/bit-packed encoder at bit widths 1–24, nulls, NaN, and
  v1/v2/PLAIN pages. It checks that the decoder reproduces them exactly and
  rejects truncation.

## Probe notes (2026-12-23)

- A Strict v2 probe on 6 of the 45 days (2022-11-20, 2022-12-23, 2023-01-26,
  2023-03-02, 2023-04-12, 2023-06-09) gave verdict **STRONG**: nearest
  family fdist 0.489 (`tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64`),
  no clone. best_bf ≈ 10.3, top op `zl.range_pack`, gap −0.96 %.
- The decoder's output for 2023-03-02 matched an independent minipq-based
  decoder byte for byte.
