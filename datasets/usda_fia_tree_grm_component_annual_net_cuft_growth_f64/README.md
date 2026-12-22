# USDA FIA TREE_GRM_COMPONENT: Per-Tree Net Annual Cubic-Foot Growth (GROWCFAL_FOREST) per State Table (float64)

One float64 sample per US state, holding every non-blank `GROWCFAL_FOREST`
value of that state's FIA DataMart `TREE_GRM_COMPONENT` table in published
row order.

## Material

FIA remeasures its permanent plots every 5-10 years. The FIADB
growth-removal-mortality (GRM) procedure classifies each tree observed on two
visits into a GRM component and derives per-tree annual growth, removal and
mortality volumes, which are published in the `TREE_GRM_COMPONENT` table. The
components are `SURVIVOR`, `INGROWTH`, `MORTALITY1/2`, `CUT1/2`,
`DIVERSION1/2` and `REVERSION1/2`. The eight Interior West states add
`N/A - MODELED` and `MORTALITY0` (see below).

`GROWCFAL_FOREST` is a tree's contribution to **net annual growth of sound
cubic-foot volume** for the all-live tree class on forest land, in cubic feet
per tree per year. Per-acre expansion uses the separate `*_TPAGROW_UNADJ_*`
columns, which are not emitted. Net growth subtracts lost volume, so the
value is signed. In the VT probe (88,135 values):

| GRM component | values | negative | zero | mean |
|---|---:|---:|---:|---:|
| SURVIVOR | 69,410 | 8,030 | 371 | 0.362 |
| INGROWTH | 8,859 | 0 | 0 | 0.332 |
| MORTALITY1 | 6,457 | all | 0 | -1.595 |
| CUT1 | 2,429 | 0 | 0 | 0.192 |
| DIVERSION1 | 603 | 0 | 0 | 0.140 |
| REVERSION1/2 | 354 | 0 | 0 | 2.03 |
| MORTALITY2, CUT2, DIVERSION2 | 23 | 0 | 15 | ~0 |

Probe statistics for RI, CT, NE and VT (2026-12-22 exports):

| state | rows | values | blank | distinct | negative | zero | f32-exact | min | max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RI | 13,934 | 9,255 | 4,679 | 9,178 | 19.7% | 0.38% | 0.39% | -18.68 | 15.80 |
| CT | 35,208 | 23,867 | 11,341 | 23,553 | 19.6% | 0.41% | 0.41% | -37.70 | 53.65 |
| NE | 24,525 | 14,211 | 10,314 | 13,991 | 24.0% | 0.39% | 0.40% | -74.09 | 36.22 |
| VT | 130,804 | 88,135 | 42,669 | 84,200 | 16.4% | 0.44% | 0.44% | -59.86 | 40.34 |

- Every value has at most 6 decimals (7-9 significant digits), and
  `repr(float)` reproduces the text exactly. Essentially only the exact zeros
  are float32-representable (f32-exact share equals the zero share to within
  0.01%), so float64 is the faithful width and this is not a widened f32.
  Build records the f32-exact share per state in the index and in
  `ingest_stats.json`.
- One quantity (FIADB column `GROWCFAL_FOREST`), one unit and one 1e-6
  decimal lattice across all 50 state tables.

National breakdown of the 9,711,757 kept values by `SUBP_COMPONENT_AL_FOREST`
(full 2026-12-22 build):

| GRM component | values | negative | zero |
|---|---:|---:|---:|
| SURVIVOR | 6,207,373 | 11.0% | 0.55% |
| INGROWTH | 1,289,778 | 0 | 0 |
| N/A - MODELED | 763,306 | 0 | 0 |
| MORTALITY1 | 630,002 | 99.88% | 0.12% |
| CUT1 | 599,089 | 0.01% | 0.02% |
| MORTALITY0 | 71,409 | 100% | 0 |
| DIVERSION1 | 65,710 | 0.01% | 9.75% |
| REVERSION2 | 56,255 | 0 | 0 |
| REVERSION1 | 17,249 | 0 | 0 |
| MORTALITY2 | 6,378 | 0 | 100% |
| CUT2, DIVERSION2 | 5,208 | 0 | 0 |

### Interior West modeled rows (one documented sub-regime)

Only the eight Interior West (RMRS) states have rows whose component is
`N/A - MODELED` or `MORTALITY0`: AZ, CO, ID, MT, NM, NV, UT and WY. In those
states they are the majority of the sample:

| state | AZ | CO | ID | MT | NM | NV | UT | WY |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| share of values | 83% | 58% | 65% | 61% | 85% | 93% | 73% | 89% |

- `N/A - MODELED` values are all non-negative and small (mean 0.06-0.50 ft3
  per year).
- `MORTALITY0` values are all negative.

From the labels, these appear to be FIA's modeled growth and mortality for
trees that lack a remeasured annual visit: the first annual panels, with
growth back-cast rather than measured on two visits. This reading is
inferred from the labels, because the user guide could not be fetched (see
License).

The rows are kept because they sit in the same published column, unit and
lattice, and FIA's own GRM estimation consumes them alongside the remeasured
rows. Dropping them would be a component filter the published file unit does
not impose. Their distribution differs, however: for example NV has 5.4%
negatives against 10-24% in eastern states. These eight samples are therefore
a regional sub-regime of the same quantity, not identical in distribution to
the eastern samples. A downstream user who wants only remeasured rows cannot
separate them from the emitted bytes alone; the component labels are not
emitted.

## Source and scope

- Portal: <https://apps.fs.usda.gov/fia/datamart/CSV/>
- Files: `{ST}_TREE_GRM_COMPONENT.zip` for the 50 states. `resources.tsv` pins
  each file's exact size, HEAD `Last-Modified` (2026-12-16/17) and sha256.
  Sizes were taken from HEAD on 2026-12-22; sha256 values come from the first
  validated download on 2026-12-22, which matched every pinned size and
  needed no refresh. Total 527,037,175 bytes: the smallest is HI at
  298,690 B and the largest is MN at 38,730,075 B.
- Each ZIP has exactly one member, `{ST}_TREE_GRM_COMPONENT.csv`. Its 78-column
  header is pinned in `scripts/pinned_header.txt`. All 50 state headers in the
  2026-12-22 download are identical to it (`states_header_differs_from_pinned`
  is empty in `ingest_stats.json`).
- Scope is the 50 US states, the same list as the accepted
  `usda_fia_p2veg_subplot_structure_cover_pct_u8`. DC, PR, VI and the Pacific
  island inventories are outside it.

## Natural record

A sample is one published state table, the DataMart's file unit. It covers
all GRM evaluations (remeasurement cycles) of that state. Rows are single
trees, far below the median floor.

Realized build (2026-12-22):

- 50 samples, 9,711,757 values, 77,694,056 bytes. The kept-bytes to ZIP-bytes
  ratio is 0.147.
- Values per sample: minimum 6,120 (HI), median 164,735.5, maximum 667,045
  (GA). Sizes are very uneven because the states' inventories differ that much.
- 6,860,875 blank cells were skipped.
- Overall shares: 14.3% negative, 0.50% f32-exact.
- Per state, the f32-exact share runs from 0.06% (NV) to 2.8% (AK), and in
  every state it is within about 0.02 percentage points of that state's
  exact-zero share.
- Per-state extremes: the lowest minimum is -896.2 (ID; large western
  mortality trees), and the highest maximum is +229.3 (CA).
- The lowest distinct-value count is 5,988 (HI). The highest mode share is
  2.8% (AK zeros).
- No state comes near the degenerate-state rule.

Per-state numbers are in the index and in `ingest_stats.json`.

## Conversion

- `GROWCFAL_FOREST` is looked up **by header name**. Column order may drift
  between exports; a full-header difference from the pinned schema is logged
  and recorded (`header_matches_pinned`) but is not fatal. Missing required
  columns are fatal.
- Each non-blank cell goes through `float(text)` to IEEE-754 binary64, with
  three checks: the value is finite, it has at most 6 decimals, and
  `Decimal(repr(v)) == Decimal(text)`. The magnitude must not exceed 10,000.
  The value is written with `struct.pack('<d')`, one per row, in file order.
  Rows are not filtered or reordered by component, cycle or species.
- Blank cells are skipped and counted (`blank_skipped`, plus a breakdown by GRM
  component in `ingest_stats.json`). A cell is blank when the tree is
  `NOT USED` or has no all-live forest-land component, which is about one
  third of rows.
- Index min/max are computed from the stored float64 values.
- Output: `samples/<id>/growcfal_forest_f64/{ST}.bin` and
  `index/<id>/samples.jsonl`.

Only `GROWCFAL_FOREST` is emitted, as the single representative series. The
following are deliberately excluded:

- `GROWTSAL_FOREST`, `GROWCFGS_FOREST`, `GROWBFSL_FOREST` and the `_TIMBER`
  variants: close siblings of the same growth quantity. In VT,
  `GROWCFAL_TIMBER` equals `GROWCFAL_FOREST` in 81,236 of the 81,884 rows
  where both are present (99.2%). `GROWTSAL_FOREST` is a different volume
  basis, but it is the same growth process.
- `REMV*` and `MORT*`: mostly zeros.
- `ANN_DIA_GROWTH` and `ANN_HT_GROWTH`: 2-decimal values with few distinct
  values.
- TPA expansion factors, diameters, CNs and dates: other quantities, IDs or
  calendar proxies.

## Degenerate-state rule

Build and verify treat any of the following as fatal: fewer than 1,000
values, fewer than 100 distinct values, or one value filling at least 50% of a
sample. No state is silently dropped. If a state ever fails these checks, the
repair must document its exclusion and change `resources.tsv` and the manifest
counts. No state comes close: the realized build has at least 5,988 distinct
values (HI) and a mode share of at most 2.8% (AK zeros).

## Scripts

- `download.sh`: downloads with curl, resumable (`-C -`, `--retry 10`,
  stall-based `--speed-limit 1024 --speed-time 120`, no `--max-time`), into a
  `.part` file that is renamed when complete.
  - Checks the pinned size, and the sha256 where one is pinned.
  - `scripts/validate_zip.py` checks:
    - ZIP magic, rejecting HTML block pages;
    - `testzip` CRCs;
    - the member name;
    - the required columns;
    - row width;
    - `STATECD`;
    - the value checks above;
    - at least 1,000 values.
  - Writes `SHA256SUMS` and per-state inventories, including the f32-exact
    share.
  - DataMart re-exports tables when new panels load. A refreshed file fails
    the pin unless `FIA_ACCEPT_REFRESH=1` is set; it is still validated, and
    `resources.tsv` should then be re-pinned.
- `build.sh` / `scripts/build_samples.py`: uses local files only, streaming
  `csv.reader` + `float`.
- `verify.sh` / `scripts/verify_samples.py`: an independent path that reads
  the whole member with `csv.DictReader` and converts with
  `Decimal -> float(Decimal)`. It compares the bytes, sha256 and every index
  field, and checks the file inventory, the manifest
  `sample_count`/`total_size_bytes`, the floors, non-degeneracy and
  finiteness.

## Breadth check

`python3 tools/autocollect/zlsim.py gate` (Strict v2), run on the full
50-state build on 2026-12-22. Verdict: **OK**. No redundant series, no sibling
clones, no fill or interleave warnings.

| metric | value |
|---|---|
| best_bf (`zl.tokenize_numeric_sorted`) | 2.48 |
| prod_geomean | 2.58 |
| gap_pct | +5.82 |
| nearest fdist | 0.128 (threshold 0.15) |

The nearest neighbors are the UCI sensorless-drive features `sdd_feat_025`,
`028`, `032` and `033`:

| neighbor | fdist | d_bf | c_top3 |
|---|---|---|---|
| `sdd_feat_025/028/032/033` | 0.128-0.132 | 17-23% | 0.31-0.34 |
| constellaration VMEC `bsupvmnc`/`bsupumnc`/`bmnc` | 0.135-0.138 | 67-72% | not recorded |
| EMPIAR `angle_psi_f64` | 0.140 | 32% | not recorded |

For the sdd features, d_bf and c_top3 are far above the clone thresholds of
0.05 and 0.10. The screener named the decimal-lattice float64 families
`gdc_tcga_star_gene_expression_tpm_f64` and
`usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64`; neither is among
the 10 nearest neighbors.

An earlier pre-check on only 4 probe states (RI, CT, NE, VT) gave gap_pct
+21.3, with EMPIAR at fdist 0.051 as the nearest neighbor. The full build is
farther from everything in feature space, but has a smaller compression gap.

## License

The data.gov catalog record "Forest Inventory and Analysis Database"
(<https://catalog.data.gov/dataset/forest-inventory-and-analysis-database>,
publisher U.S. Forest Service) lists the distribution "FIA Datamart" with
license `https://creativecommons.org/publicdomain/zero/1.0`. Its `rights`
field states:

> The U.S. Forest Service waives copyright and related rights in the work
> worldwide through the CC0 1.0 Universal Public Domain Dedication (which can
> be found at https://creativecommons.org/publicdomain/zero/1.0/).

The accepted `usda_fia_p2veg_subplot_structure_cover_pct_u8` recipe cites the
same statement for the same portal. The fs.usda.gov FIADB user-guide pages
return HTTP 403 to automated fetches, so the column semantics above come from
the column names (FIADB naming: GROW / CF / AL / FOREST) and from the measured
behaviour per GRM component, not from a quoted user-guide definition.

Citation: USDA Forest Service, Forest Inventory and Analysis Program. FIA
DataMart, TREE_GRM_COMPONENT state tables.

## Caveats

- Extraction ratio: 527 MB of ZIP for 77.7 MB of float64. The other
  77 columns are not kept. There is no leaner source, because the DataMart has
  no column projection.
- A state table concatenates all GRM evaluations, so a remeasured tree can
  appear in several cycles (one row per tree per remeasurement period). This
  is the published file unit.
- The column definition is inferred, not quoted (see License).
  MORTALITY1 trees being uniformly negative, and INGROWTH/CUT being
  non-negative, is consistent with a net-growth accounting column.
