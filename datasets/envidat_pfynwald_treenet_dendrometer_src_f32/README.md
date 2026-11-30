# envidat_pfynwald_treenet_dendrometer_src_f32

Stem radius change (SRC) from high-precision Natkon point dendrometers on Scots
pines (*Pinus sylvestris*, sensor at 1.5 m) in the WSL Pfynwald VPDrought
experiment, Valais, Switzerland. The data comes from the TreeNet database at
the LM data level, the highest quality level after automatic and manual
corrections. It is sampled every 10 minutes in µm, and each tree-year is
emitted as one little-endian float32 sample.

- Source: EnviDat package `pfynwald-vpdrought-experiment-stem-radius-change-treenet`,
  DOI [10.16904/envidat.751](https://doi.org/10.16904/envidat.751)
- License: CC BY 4.0 (package_show `license_id = "cc-by"`; `download.sh` checks
  it on every run). Cite Zweifel et al. (2026), EnviDat, doi:10.16904/envidat.751.

## Resources

| resource | bytes | pin |
|---|---:|---|
| `pfynwald_vpdrought_dendrometer_2024.zip` | 61,781,663 | S3 ETag MD5 `32e57eed22fff5996b1a7e3f6ec1dfb0`, member CRC32s |
| `pfynwald_vpdrought_dendrometer_2025.zip` | 62,493,309 | S3 ETag MD5 `9c30c26afc40eeff1b77124622f00c85`, member CRC32s |
| `package_show.json` | ~10 KB | license, DOI and resource sizes checked |

Each zip has a `10Minutes_<year>.txt` member of about 665 MB uncompressed, a
`1Day_<year>.txt` member, a metadata txt that maps `messvar_id` to the
variable, tree, treatment and sensor, and a short column description. The
10-minute member is streamed from inside the zip and is never extracted.

## Selection

The metadata lists three variables per tree. Only the first is the measured
signal:

- `Stem dendrometer signal, point automatic`: **selected** (73 messvars in 2024, 72 in 2025)
- `Stem tree water deficit, point automatic` (TWD): derived from SRC, excluded
- `Stem accumulated growth at current year, point automatic` (GRO): derived from SRC, excluded

Treatments are control, irrigation, irrigation_stop, roof, irrigation_vpd and
roof_vpd. They change the signal amplitude, not the measurement regime: there
is one site, one species, one sensor type and height, one unit and one
cadence. The build fails if a selected metadata row has a unit other than µm,
a height other than 1.5 m or a species other than *Pinus sylvestris*. It also
fails if a selected data row is not `value` / `10min` / `um`.

The family contains two installation groups with different logger
generations and print precision: 52 `PFY_TN_*` samples (26 trees on the
TreeNet plots, logger ids 98/100/103, 6-decimal values) and 92 `PFY_SC*`
samples (48 scaffold trees, sensor ids 4519–4769, 3-decimal values). They are
kept as one series because the quantity (variable_id 269 in every selected metadata row), unit, scale,
1.5 m height, Natkon sensor make, 10-minute cadence and LM processing are
identical, and the 0.001 µm grid is nested in the 6-decimal grid. The float32
low-byte entropy (Shannon entropy of `word & 0xFF`) is 6.79–6.96 bits for
every SC sample and 3.39–8.00 bits for the TN samples, so the groups overlap.
The low TN end comes from plateau-heavy sensors such as
`2024_mv8884_tree250`. The index field `installation_name` identifies the
group of each sample.

## Missing values and corrections

- Rows that are absent upstream stay absent. There is no interpolation and no
  sentinel. The index records `missing_slots` (relative to 144 slots/day for
  the calendar year) and `gap_runs` for each sample.
- `messval` values that are NA, empty or non-finite are dropped and counted
  (`na_rows_dropped`).
- Every other published LM value is kept as published. This includes the
  QC-corrected rows (`valtype = corrected`, flags such as `qc_offseason_gro`,
  `qc_src_rate`, `qc_stuck`) and the provider's gap-fill rows (`quality_flag`
  contains `fill`). Their counts are recorded per sample (`corrected_rows`,
  `fill_rows`).
- Tree-years with fewer than 1008 published values (7 days) are skipped as
  stubs. This removed only 2024 messvar 10778 (tree 671, roof), whose sensor
  started on 2024-12-31 22:10 and has 11 values. Its 2025 tree-year is kept.
- `verify.sh` applies the same rules.

## Conversion

Values are decimal text, converted to float32 by round-to-nearest. The print
precision depends on the installation group (index field `installation_name`):

- **PFY_SC\*** (92 samples, 48 scaffold trees, Natkon sensor ids
  4519–4769, 43 distinct): printed with at most 3 decimals (trailing zeros trimmed,
  sometimes with float64 repr noise, rare 4-decimal rows). 99.66% of their
  stored values equal `float32(round(x, 3))`, so the 0.001 µm grid survives
  float32 exactly.
- **PFY_TN_\*** (52 samples, 26 TreeNet-plot trees, logger ids 98/100/103):
  printed with 6 decimals, sometimes with float64 repr noise such as
  `-76.496378000000007`. Some sensors show a 1000/32768 ≈ 0.0305 µm raw
  quantum: 59.7% of the `2025_mv8863_tree109` values are exact multiples of
  125/4096 µm. Only 8.6% of TN values equal `float32(round(x, 3))`.

At |value| ≤ 1000 µm the float32 step is ≤ 6.1e-5 µm, so only the 5th–6th
printed decimals of the TN group are rounded. The per-sample median non-zero
10-minute |Δ| is 0.12–1.02 µm (median over samples 0.58 µm). Rows are sorted
by `messtime`. Duplicate or off-lattice timestamps are fatal.

Output: `samples/<id>/stem_radius_change_f32/<year>_mv<messvar_id>_tree<tree_id>.bin`.
Index rows also carry year, messvar, tree, treatment, installation, sensor,
first and last time, gap and correction counts, stored-f32 min and max, the
dominant-value fraction and the sha256.

## Realized output (2026-11-30 build)

- 144 samples (73 + 72 messvars minus one stub), 7,159,042 float32 values,
  28,636,168 bytes. The median is 52,548 values per sample (about a full year),
  and the smallest kept sample has 13,391 values.
- Over all samples: 38,399 provider gap-fill rows (0.54%), 52,702
  QC-corrected rows (0.74%) and 852 NA rows dropped: exactly 12
  (2025-12-31 22:00–23:50) in each of the 71 2025 series that run to year
  end, and none in 2024. The largest single-value fraction in any sample is 0.032.
- 74 distinct trees, 72 per year. Stored values span -1165.19 µm
  (`2025_mv8891_tree1037`) to 2479.0 µm (`2024_mv8872_tree657`).
- package_show describes "data from 2011 to 2025", but the package publishes
  only the 2024 and 2025 zips; the recipe takes both.
- Zip sha256 (pinned in `download.sh` and the manifest):
  2024 `9f666ee9…f828e833`, 2025 `4090ce60…ada20a61`.

## Upstream quirks, kept as published

- **Integer segments.** Published LM SRC satisfies SRC = GRO − TWD exactly
  (on 2024 tree 276, mv8876 / GRO mv9443 / TWD mv8950, the residual is zero on
  all 50,421 rows). The provider publishes GRO in whole µm, so wherever
  TWD = 0 (the stem at a new running maximum, i.e. growth phases) SRC equals
  the integer GRO, and these segments never decrease (for example
  `…, -1.768079, 0, 3, 4, 5, …`). These rows are flagged `observed/clean`.
  Over the output, 3.26% of all values are integer-valued and 3.05% sit in
  integer runs of 5 or more values; 142 of 144 samples contain such runs. The
  per-sample integer share ranges from 0.06% to about 10%
  (highest: `2024_mv8876_tree276`), and the longest run is 358 values
  (`2024_mv8892_tree1038`). Strictly +1 µm/step climbing runs of 5 or more are
  only 0.35% of values. This comes from TreeNet processing, is not created by
  this recipe, and is not removed.
- **Offset resets.** The provider re-zeroes every series at the year boundary,
  at YYYY-12-31 22:00 in file timestamps. All 70 of the 2024 samples that run
  to year end finish with 11–12 values (22:00–23:50) on the 2025 reference,
  starting near 0 µm, after a jump of tens to thousands of µm (45–2479 µm;
  for example mv8872 about 2400 → -77 µm on a `corrected/qc_src_rate` row,
  mv8899 860 → -207 µm). The 2025 samples that run to year end stop at
  2025-12-31 21:50. Mid-year discontinuities also occur, for example 2024
  mv8863 with jumps of about 85–90 µm. All of these are kept as published.
  SRC is relative to a per-series reference, so absolute levels and ranges
  vary from tree to tree (stored values span -1165.19 µm to 2479.0 µm).

## Scripts

- `download.sh`: package_show license, DOI and size check, then a resumable
  curl of both zips with size and MD5 check, then `scripts/check_zip.py`
  (pinned member table, full CRC inflate, header check). It logs the sha256.
- `build.sh` → `scripts/build_src.py` (local files only).
- `verify.sh` → `scripts/verify_src.py`: an independent csv.reader and struct
  re-derivation with a byte comparison, index and manifest totals, floors,
  and degeneracy checks (constant, fewer than 100 distinct values, or more
  than 50% one value).

## Notes

- 2024 and 2025 of the same tree are separate natural records and are not
  concatenated.
- Night and winter plateaus are physical (frozen or dormant stems). Some
  sensors repeat the previous value for 34–68% of steps, mostly in winter:
  `2024_mv8884_tree250` 68%, `2025_mv8884_tree250` 52% with runs up to 287
  values (about 48 h), `2024_mv8863_tree109` 39%. No single value exceeds
  3.2% of any sample. The build logs the dominant-value fraction of each
  sample, and verify fails above 0.5.
- A sibling candidate, Pfynwald sap flux density (DOI 10.16904/envidat.750),
  comes from the same experiment but uses a different sensor and measures a
  different quantity. It is kept as a separate recipe.
