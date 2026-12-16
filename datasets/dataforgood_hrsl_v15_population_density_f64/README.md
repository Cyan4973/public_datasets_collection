# HRSL v1.5 general population, 1-arcsecond populated cells (float64)

Native float64 persons-per-cell values from the Meta / CIESIN High Resolution
Settlement Layer (HRSL) v1.5 `hrsl_general` layer. These are cloud-optimized
GeoTIFF producer tiles on AWS Open Data, EPSG:4326, 1 arcsecond (~30 m)
cells. One sample is one producer tile: a 10x10-degree "global lattice"
mosaic of up to 36032 x 36032 cells. Its populated cells (finite and > 0)
are kept in raster order as a raw little-endian float64 vector.

## Source and license

- Bucket prefix: `https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/`
- Mosaic: `hrsl_general-latest.vrt` (110,123 B, ETag
  `f03af751516f1543792607b31db60146`, Last-Modified 2023-04-06), with
  `dataType="Float64"` and NoData `nan`. It references 237 tiles: 156 under
  `v1.5/` and 81 older `v1/` v1.1 tiles. Only v1.5 tiles named in this VRT
  are candidates. Other sub-versions in the bucket (502 v1.5 tifs in total)
  and the demographic sibling layers (women, men, youth, elderly, ...) are
  not used.
- License: the AWS Open Data Registry entry
  `datasets/dataforgood-fb-hrsl.yaml` ("High Resolution Population Density
  Maps + Demographic Estimates by CIESIN and Meta") states
  `License: https://creativecommons.org/licenses/by/4.0/` and lists the
  resource `arn:aws:s3:::dataforgood-fb-data/hrsl-cogs/`. `download.sh`
  re-fetches it and fails if the CC BY 4.0 URL is gone.
- Citation: Meta and Center for International Earth Science Information
  Network (CIESIN), Columbia University. 2022. High Resolution Settlement
  Layer (HRSL). Source imagery for HRSL (c) 2016 Maxar.

## What the values are

CIESIN census-unit population counts are spread evenly over the 1-arcsecond
cells where Meta's building detector found buildings in Maxar imagery. All
other cells are NaN. Each census unit therefore contributes one repeated
value, typically written with 6 decimals, over all its building cells. The
field is piecewise constant, with low cardinality and long runs along raster
rows. Realized, only 2,194 of 107.6M kept values are float32-exact (South
Africa N 1,625, Brazil 504, Algeria 65; all other tiles 0). A few
tiles also carry values with full-precision float64 tails (for example
`0.36466000000000004`), which come from the producer's own arithmetic. The
recipe does not re-round anything.

## Scope and selection (20 pinned tiles)

All 156 v1.5 files referenced by the VRT have the same layout (checked from
IFD0 of every file): BitsPerSample 64, SampleFormat 3, Compression 8
(Deflate), Predictor 1, 256x256 tiles, GDAL_NODATA nan. They total 4.94 GB.
Most of each file is all-NaN 791-byte tiles plus overviews, so file size
says little about content. The candidates were chosen for continental
spread, with two constraints. Each tile's estimated positive-cell output had
to stay moderate, so that the total remains well under 1 GB. The tile also
had to avoid fill dominance. Discovery probe (`scripts/probe_tiles.py`): IFD0
plus 60 random non-empty full-resolution tiles per file. The output estimate
is byte-weighted: (positive cells / compressed bytes) in the sample times
the file's non-empty IFD0 bytes.

| tile | region | est. MB |
|---|---|---|
| 10_lon_-10 v1.5.6 | West Africa: Mali S, Burkina Faso, Guinea N | 45 |
| 0_lon_10 v1.5.9 | Cameroon, CAR W, Chad S, Nigeria E | 24 |
| 10_lon_30 v1.5.7 | Sudan, Eritrea, Ethiopia N | 24 |
| -20_lon_30 v1.5.8 | Zambia E, Malawi, Mozambique N, Zimbabwe N | 57 |
| -30_lon_20 v1.5.2 | South Africa N (Gauteng), Botswana | 43 |
| 30_lon_0 v1.5.4 | Algeria N, Tunisia W | 49 |
| -20_lon_40 v1.5.4 | Madagascar N, Comoros, Mozambique coast | 22 |
| 20_lon_30 v1.5.5 | Egypt (Nile), Sudan N | 35 |
| 60_lon_20 v1.5.1 | Finland, Sweden N, Norway N | 22 |
| 30_lon_40 v1.5.3 | Iraq, Syria E, Iran W, Turkey SE | 50 |
| 20_lon_40 v1.5.4 | Saudi Arabia, Kuwait | 29 |
| 30_lon_60 v1.5.3 | Afghanistan, Pakistan NW, Tajikistan | 51 |
| 0_lon_100 v1.5.5 | Peninsular Malaysia, Singapore, W Borneo | 89 |
| 10_lon_120 v1.5.3 | Philippines (Luzon, Visayas) | 50 |
| -10_lon_140 v1.5.5 | Papua New Guinea | 3 |
| -20_lon_-50 v1.5.2 | Brazil (Brasilia, Bahia, Minas Gerais) | 54 |
| -10_lon_-80 v1.5.5 | Peru N, Ecuador S | 14 |
| -20_lon_-70 v1.5.4 | Bolivia, Peru SE | 17 |
| 10_lon_-90 v1.5.5 | Central America (Honduras, Nicaragua, ...) | 33 |
| 0_lon_-80 v1.5.4 | Colombia, Panama E, Venezuela W | 46 |

Realized output (build of 2026-12-16): all 20 tiles kept, none excluded,
107,638,365 float64 values, 861,106,920 bytes (the discovery estimate was
about 757 MB). Per-tile values range from 0.72M (Papua New Guinea) to 13.5M
(South Africa N); distinct values per tile range from 80 (Saudi Arabia) to
41,499 (Brazil); the largest top-value share is 17.6% (Afghanistan). The
download is 827,946,593 bytes of tiles.
Tile names give the south-west corner of the 10-degree cell.

Deliberately not taken:

- `40_lon_60` and `-40_lon_-70`: the top value covered 61% and 70% of
  sampled positive cells (fill risk).
- The very dense tiles, to stay under 1 GB: India `10_lon_70` and
  `20_lon_70`/`80`, Western/Central Europe `40_lon_0`/`10`/`20`/`-10`,
  Java `-10_lon_110` and Thailand/Myanmar `10_lon_100`, each estimated at
  150-270 MB.
- `20_lon_-90` (US Gulf / Mexico / Cuba): 12% exact zeros and very high
  cardinality in the probe, which suggested a different input generation.
  In hindsight the zero share alone is not a distinguishing criterion: the
  kept Egypt tile `20_lon_30` realized 12.4% zeros as well (see below).

Fill rule (applied by build, re-checked by verify): a tile is excluded when
its most common value covers at least 80% of its kept cells, when it has
fewer than 100,000 kept cells, or when it has fewer than 5 distinct values.
Build fails if fewer than 16 tiles remain or if the output exceeds 1 GB.

## Missing-value policy

- NaN cells (NoData: no building detected) are dropped. They are the vast
  majority of every tile.
- Exact `0.0` cells are dropped too. These are building cells allocated zero
  people. Realized: 13 of 20 tiles contain them, 1,575,782 in total (1.4% of
  finite cells); most tiles are under 3%, but Egypt `20_lon_30` has 603,533
  (12.4%) and South Africa `-30_lon_20` 388,931 (2.8%). Both kinds mean "no
  allocated population". The zero cells' positions are not recoverable from
  the output (the NaN positions are not either).
- Negative or infinite values are fatal in build and verify.
- Every stored value is finite and > 0. `verify.sh` re-checks this on the
  written files. Per-tile `nan_cells_dropped` and `zero_cells_dropped` are in
  `samples.jsonl`.

## Conversion and order

`scripts/hrsl.py build` parses the BigTIFF IFD0 only (overview IFDs are never
read) and asserts the layout tags for every file: size, 64-bit,
SampleFormat 3, Deflate, Predictor 1, 256x256 tiles, nodata nan, and a
1-arcsecond pixel scale. Any other value is rejected. It then inflates each
tile (all-NaN tiles are recognized by identical compressed bytes) and walks
the tiles in TIFF tile-index order: row-major over the tile grid, north to
south and west to east. Inside each tile it reads rows top to bottom,
trimming the columns and rows beyond the raster edge. The kept values are
written as little-endian float64. Index `min`/`max` are computed from the
stored float64 values, and `distinct_values`, `top_value_fraction` and
`float32_exact_values` are reported per sample.

## Verification

`scripts/hrsl_verify.py` is written separately from the build code:

- it reads the TIFF directory with seeks and `int.from_bytes`;
- it inflates with `zlib.decompressobj` and decodes cells with
  `array('d')`;
- it skips all-NaN rows by counting the NaN byte pattern;
- it classifies values with `math.isnan` / `math.isinf`.

With that, it re-derives the full byte stream of each tile and compares it
with the sample, re-applies the policy and the fill rule, and checks:

- SHA-256 of the downloads against the download record;
- index fields and min/max;
- finite > 0 for every stored value;
- distinct counts, non-constancy and duplicate content;
- manifest `sample_count` and `total_size_bytes`.

## Relation to existing families

The nearest accepted family is `jrc_ghsl_pop_e2020_1km_population_grid_f64`.
It is a continuous modelled disaggregation on a 1 km Mollweide grid, with
native 0 and -200 NoData kept in place and 9.2% of positives float32-exact.
HRSL is a 30 m building-mask allocation: masked streams of piecewise-constant
6-decimal values with very low cardinality (tens to hundreds of distinct
values per 60 sampled tiles). It is expected to differ in byte statistics,
but the Strict v2 comparison against GHSL is the real test.

## Files

- `sources.tsv`: the 20 pinned tiles (URL, size, ETag, Last-Modified, raster
  size, IFD0 tile statistics, origin, region, probe estimate)
- `download.sh`, `build.sh`, `verify.sh`
- `scripts/hrsl.py`: decoder, self-test, download check, build
- `scripts/hrsl_verify.py`: independent verifier
- `discover.sh`, `scripts/probe_tiles.py`: how candidates were resolved
  (not used by the pipeline)
