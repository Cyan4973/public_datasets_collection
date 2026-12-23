# NOAA OCS Hydrographic Survey Data: Port of Corpus Christi multibeam sounding depth Z (m, MLLW), float64

Per-sounding seabed elevation relative to Mean Lower Low Water (metres, negative
below MLLW) of the qualified multibeam echosounder (MBES) channel and berth
condition surveys that the Port of Corpus Christi Authority delivers to NOAA's
Office of Coast Survey (OCS). The surveys are distributed through NOAA Open Data
Dissemination (NODD) in the public bucket `s3://noaa-ocs-hydrodata-pds`.

- One sample is one survey (an E-number STAC item): the Z of every sounding in
  `<id>_MB_MLLW_1of1.parquet`, in stored row order.
- Values are the 8 stored little-endian IEEE-754 bytes of the Z member of each
  WKB PointZ, unchanged.
- Only surveys whose stored row order is the natural ping/swath order are
  collected (see "Row-order regime" below).
- Only surveys on the metric ~1 cm tick grid are collected. Feet-derived surveys
  (0.1 ft steps rounded to mm) are excluded (see "Tick-lattice regime" below).
- Scope is 94 surveys from 2023 to 2026, about 61 MB of parquet downloaded.

## Source and selection

- Registry: <https://registry.opendata.aws/noaa-ocs-hydrodata/>. STAC catalog:
  `https://noaa-ocs-hydrodata-pds.s3.amazonaws.com/catalog.json`.
- Each STAC item lives at `Qualified/<id>/<id>.json`. Its data assets live under
  `03-Staging/Qualified/<id>/`.
- `discover.sh` documents the resolution and `scripts/discover.py` does the
  selection. The 2026-12-23 listing had 2,696 keys under `03-Staging/Qualified/`
  and 423 STAC items. An item is selected when:
  - `"Source Institution" == "Port of Corpus Christi"` and
    `"Data License Type" == "CC-BY-4.0"` (195 items), and
  - it has an `<id>_MB_MLLW_1of1.parquet` asset (191 items). The 4 items that
    carry only singlebeam `VB` data are dropped.
- Re-issues: one survey was published twice. Oil Dock 8 on 2025-02-17 appears
  as E00288 (project ESD-HSD-25, 28,149 soundings) and again as E01622 (project
  ESD-K906-POCC-26, 31,182 soundings, with a Descriptive Report). Their
  footprints overlap by 98%. Only the later re-issue, E01622, is kept.
  - No other pair shares a survey name and date.
  - Other footprint overlaps on the same date are adjacent docks, not re-issues.
  - None of the selected IDs appears under `03-Staging/Unqualified/`.
- Off-lattice exclusion (build phase, 2026-12-23): three otherwise selected
  2023 surveys store Z values that are not on the 0.001 m lattice. These are
  E00557 and E00558 (project ESD-HSD-24) and E00641 (ESD_HSD-25). Their values
  are feet-derived: for example, E00641's footer Z values -4.2278808 and
  -3.7225224 are exactly -13.871 ft and -12.213 ft times 0.3048. A full decode
  of E00557 found all 64,270 of its rows off the lattice. The first download
  run stopped on E00557. The other two were found by reading the footer WKB
  statistics (the two extreme Z values per file) of all 190 pinned files with
  64 KB tail range requests. The other 187 files had both footer Z values on
  the lattice. Per the lattice policy, the three surveys are excluded whole and
  listed with their reasons in `excluded_surveys.tsv`.
  `scripts/hydro_z.py` refuses to run if any of them reappears in
  `surveys.tsv`.
- Row-order exclusion (repair 1, 2026-12-23): 56 otherwise valid surveys store
  their rows as a random spatial permutation. They are excluded whole and
  listed in `excluded_surveys.tsv` with their measured `local_step_fraction`
  (see "Row-order regime" below).
- Feet-lattice exclusion (repair 2, 2026-12-23): 37 otherwise valid surveys
  store Z as the 0.1 ft (0.03048 m) lattice rounded to mm. They are excluded
  whole and listed in `excluded_surveys.tsv` with their measured
  `ft_lattice_share` (see "Tick-lattice regime" below).
- `surveys.tsv` pins 94 surveys. Each row gives the survey id, name, dates,
  project, license, key, size, S3 ETag (md5) and the parquet SHA256 published in
  the STAC item. That SHA256 matched the fetched bytes for every probed file.
- The bucket is updated continuously, and objects are re-copied now and then
  with unchanged bytes (LastModified moves). Surveys added after the listing are
  ignored.

By year, the 94 surveys split as 2023: 8, 2024: 4, 2025: 57 and 2026: 25.
Parquet sizes range from 186,898 B to 1,270,292 B, with a median of 616,546.5 B
(61,220,300 B in total). The largest sample's share of the output is reported in
`ingest_stats.json` (2.16%).

## Row-order regime

The stored row order of these parquet files falls into two clean regimes.
`local_step_fraction` is the share of adjacent rows (stored order) whose
horizontal distance `hypot(dx, dy)` is under 5 m. In the 187 lattice-valid
surveys of the 2026-12-23 listing:

- 131 surveys are stored in natural ping/swath order: `local_step_fraction`
  0.805 to 0.925 (0.826 to 0.925 for the 94 kept after repair 2). Per-survey median adjacent |dz| is 0.030 to 0.271 m (median
  0.082 m).
- 56 surveys are stored as a random spatial permutation of their points:
  `local_step_fraction` 0.0023 to 0.0211, with no dependence on lag (the judge
  measured a median adjacent |dz| of 1.08 m). These include the three large
  Barge Canal surveys of 2025-12-08 (E01613, E01614, E01615), and they
  held 57% of the earlier 187-survey output.
- Nothing falls between 0.022 and 0.80. Both regimes occur in every project
  and year, so no metadata field separates them, and the per-file
  measurement is the selection rule.

Only the ping-ordered regime is collected. `scripts/hydro_z.py` requires
`local_step_fraction >= 0.5` in `check-file`, `build` and `verify` (fatal),
and writes it, rounded to 6 decimals, into every index row. `verify` recomputes
it independently from the unpacked (x, y) doubles and compares. No survey is
ever reordered. The permuted surveys are not turned into a second series: a
randomly shuffled point set is not natural sequential material.

## Tick-lattice regime (repair 2)

Every kept value is an exact mm decimal (`round(z*1000)/1000 == z`). The
earlier claim of "a single lattice (1 mm)" was wrong, though: the 131
ping-ordered surveys contain two tick lattices, and the mm check could not
tell them apart. `ft_lattice_share` is the share of a survey's distinct Z
values with `|z - round(z/0.03048)*0.03048| <= 0.0005` m:

- 94 surveys (2,984,693 soundings) are on a metric ~1 cm grid:
  `ft_lattice_share` 0.094 to 0.103, which is close to the ~1/30 expected by
  chance for a 1 mm tolerance band. Pooled over these surveys, the gaps between
  sorted distinct mm values are mostly 9 mm (82,811), 12 mm (34,431), 10 mm
  (17,323) and 13 mm (4,601). Only 570 of 143,340 gaps are 30 or 31 mm, and
  the last mm digit falls on just 3 values (7, 8, 9) in about 95% of distinct
  values. So the effective resolution is about 1 cm, stored as mm-decimal
  doubles.
- 37 surveys (1,227,753 soundings, 29% of the 131) are feet-derived: 0.1 ft
  steps converted to metres and rounded to mm. Their `ft_lattice_share` is
  0.978 to 0.988, and 98.6% to 100% of their distinct gaps are 30 or 31 mm. All
  of them are 2023-09 to 2024-09 surveys of projects `ESD_HSD-25` /
  `ESD-HSD-25`. Other surveys of the same projects are metric, so the project
  field alone does not separate the regimes.
- Nothing falls between 0.103 and 0.978.

Only the metric regime is collected. `value_policy` in `scripts/hydro_z.py`
(shared by `check-file`, `build` and `verify`) requires
`ft_lattice_share < 0.5` (fatal) and writes it, rounded to 6 decimals, into
every index row. `verify` recomputes it independently from the unpacked sample
doubles in integer millimetres: `|100*mm - k*3048| <= 50` in units of 0.01 mm.
It requires the result to equal the index value, and it requires the share of
30/31 mm distinct gaps to stay below 0.5. The feet-derived surveys are not
rescaled, re-rounded, or collected as a second series. This is the same
feet-origin rule that excluded E00557, E00558 and E00641; those three were
simply not rounded to mm.

## License

- Every selected STAC item states `"Data License Type": "CC-BY-4.0"`.
  `download.sh` re-fetches each item and fails if the license or institution
  differs.
- The bucket registry entry (`awslabs/open-data-registry`,
  `datasets/noaa-ocs-hydrodata.yaml`) says: "NOAA data disseminated through
  NODD are open to the public and can be used as desired ... NOAA requests
  attribution". It also says: "Qualified data is cleared for application to the
  navigation products and for public distribution without restriction."
- Attribution: Port of Corpus Christi Authority, via NOAA Office of Coast
  Survey / NODD.

## Decode

The files are written by `parquet-cpp-arrow 15.0.1` from geopandas. Each has one
row group, SNAPPY compression and three columns: `Uncertainty` FLOAT,
`Classification` INT32 and `geometry` BYTE_ARRAY. The GeoParquet `geo` metadata
declares WKB encoding and CRS EPSG:6343 (NAD83(2011) / UTM 14N).

`scripts/hydropq.py` is a pure-stdlib reader:

- The snappy, Thrift and RLE code is copied from the accepted
  `cern_colliderml_*/scripts/minipq.py`. BYTE_ARRAY/WKB support is new.
- It decodes the geometry chunk: a PLAIN dictionary page, then DATA_PAGE v1
  pages with RLE definition levels and RLE_DICTIONARY indices, then pyarrow's
  PLAIN fallback pages once the dictionary cap is reached (seen in larger files).
- Every value must be a 29-byte WKB with byte order 0x01 and type 1001 (PointZ).
- The sample is bytes 21..29 (Z) of each row, concatenated in stored row order.
  Nothing is sorted or rounded.
- Each point is unique, so pyarrow's dictionary indices are 0, 1, 2, ... in
  row order, and dictionary order equals stored order. How spatially local
  the stored order is depends on the survey (see "Row-order regime"); only
  ping-ordered surveys are kept.

`scripts/selftest_hydropq.py` runs before download, build and verify. It builds
synthetic GeoParquet files with its own Thrift, snappy and RLE writers and
covers:

- dictionary-only, dictionary + fallback, mixed and plain-only page layouts;
- index widths up to 17 bits;
- both codecs;
- rejection of nulls, 2D, big-endian and PointZM WKB, out-of-range indices,
  v2 pages, corrupt pages and truncated or overlong chunks;
- the recipe-level policy checks, including a metric 1 cm grid that must pass
  and a 0.1 ft lattice rounded to mm that must fail the `ft_lattice_share` check.

## Value policy (build and verify, all fatal)

- No null geometry. Every Z is finite and lies in [-40, 5] m.
- Every Z is exactly on the 0.001 m lattice: `round(z*1000)/1000 == z`.
- The survey's median Z is below 0. This is the sign convention; signs are
  never flipped.
- The CRS is EPSG:6343.
- The X/Y extent equals the GeoParquet bbox.
- The decoded WKB extremes equal the footer statistics. parquet-cpp-arrow 15
  stores the unsigned-lexicographic max in `min_value` and the min in
  `max_value`, so the check is on the set of the two.
- The row count equals the footer's num_rows.
- Each survey has at least 1,000 soundings and at least 10 distinct values.
- Row-order regime: `local_step_fraction >= 0.5` (see above).
- Tick-lattice regime: `ft_lattice_share < 0.5` (see above).

A survey that violates the datum, lattice, sign or row-order policy is
excluded whole: it is removed from `surveys.tsv` and recorded in
`excluded_surveys.tsv`, never mixed in. Three off-lattice feet-derived 2023
surveys, 56 randomly permuted surveys and 37 feet-lattice surveys rounded to mm
were excluded this way (see above).
`download.sh` records every survey that fails semantic validation and then
fails at the end of the run, so one run reports all offenders.

`verify.sh` re-decodes every survey and checks the samples by a separate path:
it unpacks the (x, y, z) doubles, re-packs the z values and compares them
byte-for-byte with the sample. It also checks:

- every index field, with min/max recomputed from the stored doubles and
  `local_step_fraction` recomputed from (x, y) and `ft_lattice_share` recomputed
  in integer millimetres;
- that the sample directory holds exactly one file per pinned survey;
- that no two samples have the same content;
- the median sample size against the floor;
- the manifest totals.

## Probe results (15 surveys, 2023-2026, before the full download)

- All files share the same schema, writer and CRS.
- 100% of Z values are exact mm decimals. The 0.1 ft lattice was not checked
  at the time (see "Tick-lattice regime"). All values are negative, between
  -19.6 m and -0.98 m.
- A survey has 463 to 1,708 distinct values, and from 8,803 to 85,830
  soundings (median about 39.7k).
- Early Strict v2 (`zlsim.py gate` on these 15 samples): verdict STRONG.
  - Nearest family: `hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64:reach_vertex_lon_f64`,
    fdist 0.445.
  - Best brute-force ratio 8.96, against a production geomean of 8.36
    (gap -8.2%).

## Realized output (repair-2 build 2026-12-23)

- 94 samples, 2,984,693 soundings, 23,877,544 bytes of float64.
- Soundings per survey: min 8,673, median 30,383.5, max 64,461. The largest
  sample is 2.16% of the output.
- By year: 2023: 8, 2024: 4, 2025: 57, 2026: 25.
- `local_step_fraction` of the kept surveys: 0.826156 to 0.924892.
- `ft_lattice_share` of the kept surveys: 0.093771 to 0.103163.
- Every geometry chunk had one dictionary page and one RLE_DICTIONARY page.
  39 PLAIN fallback pages appeared across the larger surveys.
- Every survey passed the full value policy: mm lattice, feet-lattice share,
  range, sign, CRS, bbox, footer statistics and row-order regime.
- The driver re-measures Strict v2 on this 94-survey output. The numbers below
  are pre-repair-2 (131 surveys, including the 37 feet-lattice surveys).
- Pre-repair-2 full-output Strict v2 (`zlsim.py gate`): verdict STRONG, not redundant, no
  sibling clones, no fill or interleave warnings.
  - Nearest family: `hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64:reach_vertex_lon_f64`,
    fdist 0.471 with compression loss d_bf 0.207.
  - Next: `ibl_bwm_wheel_encoder_position_rad_f64` (fdist 0.535) and
    `tr_ood:usgs_water_temp_c_f64` (fdist 0.560, d_bf 0.192).
  - Own ratio 9.57 (top op `zl.tokenize_numeric_sorted`), against a production
    geomean of 8.62 (gap -7.6%).
  - Before the repair (187 surveys, including the permuted ones) it was fdist
    0.416, ratio 8.43 against 7.99.

## Novelty

- No recipe, registry row or ledger entry uses `noaa-ocs-hydrodata`.
- The nearest existing material is a different archive and product:
  - `ncei_nos_hydro_survey_geodas_sounding_depth_dm_i16`: digitized smooth
    sheets, 16-bit decimetres;
  - raw multibeam datagram families at u16/f32;
  - `noaa_ocs_bluetopo_4m_bathymetry_elevation_f32`: the OCS compiled 4 m
    gridded bathymetric surface, which may ingest these surveys. It is a
    different product and representation (an interpolated raster in f32),
    not per-sounding points in survey order.
- This recipe collects the qualified, datum-reduced (MLLW) navigation
  deliverable: decimal-lattice doubles.

## Questionable points

- The Z values are millimetre-decimal doubles whose effective resolution is
  about 1 cm, so a judge could see them as int32 mm (or cm) widened to f64.
  The source representation, however, is the IEEE double in the WKB, and it
  is kept as-is.
- The row-order selection keeps 131 of 187 lattice-valid surveys. Row order is
  a property of how each file was written, not of the terrain. That selection
  removed the three largest surveys, so the kept samples are all under 65k
  soundings. The feet-lattice selection then keeps 94 of those 131.
- Two tick regimes were found inside the same operator and projects (repair 2).
  Only the metric ~1 cm surveys are kept; 37 feet-derived surveys are excluded
  by a per-file measurement, because no metadata field separates them. As a
  result, 2023-2024 are thin (12 of 94 surveys) and 2025-2026 dominate.
- Repeat surveys of the same docks across 2023-2026 share terrain. They are
  distinct surveys on distinct dates, not duplicates.
- One operator covers one waterway. That is homogeneous on purpose; other
  institutions (different datums, units and sonar systems) are excluded.
