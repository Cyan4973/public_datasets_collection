# LRO LOLA GDR polar per-pixel laser-return count maps (LDEC), native uint8

Dataset id: `nasa_pds_lro_lola_gdr_polar_shot_count_u8`

## What it is

The Lunar Orbiter Laser Altimeter (LOLA) team publishes, next to each polar
gridded elevation map (LDEM), a **count map** (LDEC). An LDEC map gives, per
polar-stereographic pixel, the number of LOLA laser returns (spots of the
5-spot, 28 Hz, 1064 nm altimeter) used to grid the LDEM pixel. The PDS3 label
calls the image `NAME = COUNT` and describes it as "the number of data
points used to generate the polar gridded map products for the corresponding,
similarly named, LDEM file".

The texture comes from LRO's near-polar orbit ground tracks. Counts rise toward
the pole, where tracks converge, and grow with pixel area. A value of 0 means no
return fell in the pixel; the LDEM is interpolated there.

- PDS data set: `LRO-L-LOLA-4-GDR-V1.0`, product version `V2.1`, producer LRO
  LOLA Team (D. E. Smith, GSFC). The files sit in PDS Geosciences volume
  `lrolol_1xxx`, under `data/lola_gdr/polar/img/`.
- Generation, as each label states it:
  - north maps: `PRODUCT_CREATION_TIME = 2016-09-15`, data 2009-07-13 to
    2016-04-21, "through mission phase LRO_ES_45";
  - south maps: `2017-06-15`, data 2009-07-13 to 2017-02-02, "through mission
    phase LRO_ES_54".

  The candidate card said ES_45 for all maps. That is only true for the north.
  So north and south come from the same pipeline and product version, but cover
  slightly different spans of the mission.

## Samples

There is one sample per complete map product, copied unchanged from the `.img`
file. Each sample is a raw `uint8` raster in row-major order as stored (LINES
rows of LINE_SAMPLES bytes). Nothing is tiled, cropped or resampled. There is
one primary series, `lola_ldec_polar_count_u8`.

| product | pole | pixel | cap | shape | bytes | label max |
|---|---|---|---|---|---|---|
| ldec_75n_120m | N | 120 m | 75-90N | 7624² | 58,125,376 | 199 |
| ldec_80n_80m | N | 80 m | 80-90N | 7600² | 57,760,000 | 98 |
| ldec_85n_40m | N | 40 m | 85-90N | 7584² | 57,517,056 | 36 |
| ldec_875n_20m | N | 20 m | 87.5-90N | 7584² | 57,517,056 | 13 |
| ldec_75s_60m | S | 60 m | 75-90S | 15248² | 232,501,504 | 159 |
| ldec_80s_40m | S | 40 m | 80-90S | 15200² | 231,040,000 | 76 |
| ldec_875s_20m | S | 20 m | 87.5-90S | 7584² | 57,517,056 | 28 |

Total: 7 samples, 751,978,048 bytes (= values).

**The maps are nested binnings of overlapping polar areas at different
resolutions (20-120 m).** For example, the 87.5° maps cover the innermost part
of the 75° and 80° maps of the same pole, at a finer pixel. The count range
scales with pixel size: label maxima run from 13 to 199. No two kept maps share
both pole and pixel size, and `scripts/ldec.py` and `verify.py` enforce this.
Two maps with the same pole and pixel size are crops of one another: the
screener found the centre row of `ldec_85s_40m` byte-identical to the matching
row of `ldec_80s_40m`.

### Unsigned values despite `LSB_INTEGER`

The labels declare `SAMPLE_TYPE = LSB_INTEGER`, which in PDS3 nominally means
signed. The values are counts, though, with `MINIMUM = 0`, and
`MAXIMUM = 199` (75N_120M) and `159` (75S_60M) are above 127. They are therefore
unsigned counts and are stored as `uint8`. `SCALING_FACTOR = 1` and
`OFFSET = 0`, so there is no physical scaling.

### Zeros

0 is a real count of zero returns, so it stays in place. Each index row records
`zero_fraction`, `distinct_values`, `mode_value` (most frequent value) and `mode_fraction`.
Realized whole-map zero fractions (build 2026-12-21): 75N_120M 0.394,
80N_80M 0.416, 85N_40M 0.418, 875N_20M 0.532, 75S_60M 0.322, 80S_40M 0.358,
875S_20M 0.322. In every map 0 is the most common value. Distinct values per
map: 177, 98, 35, 14, 122, 70, 27. Build and verify fail if any
single value fills 80% or more of a map. The square maps also cover corners
outside the nominal latitude cap. Those corners are binned like the rest of the
map.

## Selection

All 38 polar LDEC maps, with label facts, can be re-listed with `discover.sh`,
which is authoring-time only. The candidates were the native 8-bit maps at
20-120 m that are under ~900 MB, with at most one map per (pole, pixel size).
The screened plan was then kept:

| u8 alternative at 20-120 m | why not taken |
|---|---|
| ldec_85s_40m | byte crop of ldec_80s_40m (screener check) |
| ldec_60n_120m | same pole/scale as 75n_120m (larger cap, 241 MB) |
| ldec_80n_40m | same pole/scale as 85n_40m (larger cap, 231 MB) |
| ldec_85n_20m, ldec_85s_20m | same pole/scale as the 87.5° 20 m maps |
| ldec_75n_60m | north 60 m; 52-65% zeros in probe rows (sparse), 232 MB |
| ldec_60n_60m, ldec_60s_60m, ldec_75n_30m, ldec_75s_30m, ldec_80n_20m, ldec_80s_20m, ldec_45n_100m | 830-963 MB each |

The 5 m and 10 m maps are sparse (about 92% zeros on the probe of 875S_5M). All
16-bit maps are excluded: the 45° maps except 45N_100M, the 200-400 m maps, and
60S_120M, 75S_120M and 80S_80M. The byte-exact crop relation was checked only
for the 85S/80S 40 m pair. The other same-scale pairs are larger caps on the
same projection and pixel size.

## Pipeline

- `download.sh` fetches the 7 `.lbl`/`.img` pairs from PDS Geosciences, using
  curl resumable into `.part` files (`-C -`, `--retry 10`,
  `--speed-limit 1024 --speed-time 120`, no `--max-time`). It falls back to the
  LOLA team mirror `imbrium.mit.edu/DATA/LOLA_GDR/POLAR/IMG/`, which uses
  upper-case names. Every file must match the size and MD5 pinned in
  `sources.tsv`. Those values come from the PDS volume MD5 list
  `lrolol_1xxx_261215.md5`; the label MD5s were re-checked against fetched
  labels. The script then parses each label (`scripts/ldec.py
  validate-downloads`) and requires the following:
  - DATA_SET_ID `LRO-L-LOLA-4-GDR-V1.0`, PRODUCT_VERSION_ID `V2.1`,
    INSTRUMENT_ID `LOLA` and `IMAGE NAME = COUNT`;
  - `SAMPLE_BITS = 8`, `SAMPLE_TYPE = LSB_INTEGER`, `SCALING_FACTOR = 1` and
    `OFFSET = 0`;
  - `RECORD_TYPE = FIXED_LENGTH` and
    `LINES = LINE_SAMPLES = FILE_RECORDS = RECORD_BYTES`;
  - `.img` size equal to `LINES*LINE_SAMPLES`;
  - pixel scale, product creation date and mission phase matching
    `sources.tsv`.

  It writes `download_inventory.json` with each file's SHA-256.
- `build.sh` works from local files only. It re-checks the label and the MD5,
  and the SHA-256 against the inventory. It recomputes the uint8 histogram and
  asserts min/max == label MINIMUM/MAXIMUM, then applies the fill rule (no value
  ≥ 80%), ≥ 6 distinct values and max ≥ 4. It then writes
  `samples/<id>/lola_ldec_polar_count_u8/<product>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json` (with the
  full histograms).
- `verify.sh` (`scripts/verify.py`) does not import the build module. It
  re-parses labels with plain regexes and streams the `.img` and the sample
  side by side, requiring byte equality, the MD5 and the SHA-256. It recomputes
  the histogram with `collections.Counter` and re-checks every index field, the
  label min/max, zero fraction, the fill and degeneracy rules, that the central
  rows are not identical, the no-duplicate (pole, scale) rule, and the manifest
  totals.
- Both the download and the build run the label-parser self-test first. It
  covers synthetic labels, including rejection of 16-bit, scaled, offset,
  MSB-integer, wrong-name, unbalanced and max>255 labels, plus histogram
  checks with values above 127.

## License

Under NASA's Science Mission Directorate open scientific data policy
(https://science.nasa.gov/researchers/science-data/science-information-policy/),
information produced from SMD-funded scientific research must be made
publicly available. LOLA GDR products are distributed anonymously by the NASA
PDS Geosciences Node, with no use restriction in their labels or the volume
readme. Cite LRO LOLA Team / D. E. Smith et al., LRO-L-LOLA-4-GDR-V1.0, NASA
PDS. This is the same terms basis as the accepted
`nasa_pds_lola_rdr_spot_radius_range_i32` recipe, which uses the same PDS volume.

## Novelty

The nearest local families:
- `nasa_pds_lola_rdr_spot_radius_range_i32` comes from the same instrument and
  volume, but uses the per-shot RDR tables: int32 radius and range, not gridded
  counts.
- `pgc_arcticdem_v41_mosaic_dem_count_u8` is a per-pixel count of stereo strip
  DEMs, which forms piecewise-constant plateaus bounded by strip footprints.

LDEC counts are Poisson-like small integers laid down along orbit tracks and
sampled by a laser. On probe rows they compress to zlib 0.25-0.49. Novelty kind:
new quantity (gridded laser-altimeter observation counts).

Pipeline note from the screener: `tools/autocollect/novelty.py` currently
crashes with `Invalid IPv6 URL` on a malformed URL in some recipe script. The
screener ran a patched copy.
