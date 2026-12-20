# NASA G-LiHT lidar canopy height model (float32, per flight-line strip)

One primary series, `gliht_chm_canopy_height_f32`: native IEEE float32 canopy
height (m above ground) on a 1 m UTM grid. Each sample is one whole G-LiHT
flight-line strip CHM GeoTIFF (`<campaign>_l<L>s<S>_CHM.tif`), emitted
bit-exactly as a raw row-major little-endian float32 raster. NaN (outside the
swath) and exact zeros (ground) stay in place.

## Source

- NASA Goddard G-LiHT (Lidar, Hyperspectral & Thermal) airborne imager, public
  file tree <https://glihtdata.gsfc.nasa.gov/files/G-LiHT/> (1,614 campaign
  directories on 2026-12-20).
- Product: `<campaign>/lidar/geotiff/<campaign>_CHM.tar.gz`. NASA computes the
  CHM as the lidar DSM minus the DTM. Only the CHM is used: no CHM_mean,
  CHM_rugosity, DSM, DTM, slope, aspect, metrics, reflectance or
  `*_mosaic_CHM.tif` aggregates.
- 30 pinned campaigns, 442,335,657 download bytes (4,243,671,040 bytes
  uncompressed), listed in `sources.tsv` with Content-Length, Apache ETag,
  Last-Modified, and gzip trailer CRC32/ISIZE.

## License

The rights rest on **NASA's Earth Science Data and Information Policy** and
**US Government work status**. There is no Creative Commons tag on the files.
The G-LiHT portal FAQ (<https://glihtdata.gsfc.nasa.gov/>, "How do I cite
G-LiHT data in my paper?", fetched 2026-12-20) says:

> NASA's Earth Science Program and promotes the full and open sharing of data
> with all users, in accordance with NASA's Data and Information Policy.

The sentence above is quoted verbatim, including the missing words at its
start. The policy link points to
<http://science.nasa.gov/earth-science/earth-science-data/data-information-policy/>.
NASA GSFC staff produce the products (PI Bruce Cook), so they are US
Government works (17 U.S.C. 105).

Required citation (from the same FAQ):

> Cook, B. D., L. A. Corp, R. F. Nelson, E. M. Middleton, D. C. Morton,
> J. T. McCorkel, J. G. Masek, K. J. Ranson, V. Ly, and P. M. Montesano. 2013.
> NASA Goddard's Lidar, Hyperspectral and Thermal (G-LiHT) airborne imager.
> Remote Sensing 5:4045-4066, doi:10.3390/rs5084045.

## Selection (`discover.sh`, authoring time only)

Five regional strata by campaign prefix:

| stratum | prefix | region |
|---|---|---|
| AK | `AK_` | interior and southwest Alaska boreal forest, wetlands, shrub/tundra |
| PR | `PR_` | Puerto Rico subtropical forest |
| MX | `AMIGACarb_` | Mexico dry and tropical forest (AMIGACarb FIA plots) |
| FL | `FL_` | Florida wetlands, pine flatwoods, hammocks |
| NE | `ME_`, `MA_` | Maine / Massachusetts temperate forest |

In each stratum, names are sorted bytewise and visited in golden-ratio order.
Names marking calibration, test, backup or superseded copies are skipped. A
campaign is kept when its CHM tar exists with 1–30 MB Content-Length (small to
medium archives) and its gzip ISIZE differs from every campaign already kept
in the stratum (an identical uncompressed size means a re-flight of the same
strip footprint, e.g. the PR BG0 plot flown on several days). Each stratum
keeps 6 campaigns. The rule is pinned in `discover.sh` and the result in
`sources.tsv`. download/build/verify make no live listing.

Strip rule (build and verify, `scripts/gliht_chm.py`):

- Only members named exactly `<campaign>_l<L>s<S>_CHM.tif` are used, sorted
  by (L, S).
- A strip is dropped if it is all NaN, if one value fills ≥ 80% of its pixels
  (NaN payloads count as one value, ±0 as one value), or if it has fewer than
  10,000 finite non-zero heights. Infinities are fatal.
- Of the n qualifying strips: all are kept if n ≤ 4, otherwise indices
  `floor((2j+1)·n/8)` for j = 0..3. This keeps every campaign's contribution
  bounded and spreads the picks along the flight.
- Every decision is logged in `filtered/<id>/ingest_stats.json`.

## Decode

Every CHM member must have this layout, which the probes found in campaigns
from 2012 to 2025:

- classic little-endian TIFF (`II`, magic 42)
- one band, BitsPerSample 32, SampleFormat 3 (IEEE float)
- Compression 1, no predictor, PlanarConfiguration 1
- strips with one or more rows each, no tiles
- StripByteCounts exactly rows·cols·4
- GDAL_NODATA absent (as observed) or NaN

Any other layout (LZW/Deflate, predictor, tiles, big-endian, BigTIFF, integer
or 16-bit samples) fails `download.sh` validation and `build.sh`. Container
bytes are never emitted. A failing campaign would be replaced in
`sources.tsv`, not decoded loosely.

## Missing values

- NaN (bit pattern 0x7FC00000) is the implicit nodata outside the swath. It
  is kept bit-exactly in place, never filled or dropped.
- Exact zeros and tiny negative floating-point noise (≈ -1e-13, from the
  producer's DSM-DTM subtraction) are kept.
- Index `min`/`max` ignore NaN and are computed from the stored float32
  values.
- NaN typically covers 20–75% of a kept strip. The ≥ 80% rule bounds it.

## Output

- `samples/nasa_gliht_lidar_canopy_height_model_f32/gliht_chm_canopy_height_f32/<campaign>__l<L>s<S>.bin`
- `index/nasa_gliht_lidar_canopy_height_model_f32/samples.jsonl`, which adds
  shape, campaign, stratum, source member, NaN/zero/distinct counts, dominant
  fraction, min/max and sha256 to the standard fields.

Realized scope (build 2026-12-20): 116 strips, 630,212,492 bytes
(157,553,123 float32 values) from 30 campaigns. 483 CHM strips were seen:
419 qualified, 46 were dropped for a dominant value ≥ 80%, 5 for being all
NaN and 13 for having fewer than 10,000 finite non-zero heights. Strip sizes
range from 0.95 to 44.7 MB (median 3.3 MB). Per stratum (strips / bytes):

| stratum | strips | bytes |
|---|---|---|
| AK | 22 | 99,159,060 |
| PR | 23 | 77,931,984 |
| MX (AMIGACarb 2012) | 24 | 315,391,856 |
| FL | 24 | 69,905,836 |
| NE (ME/MA) | 23 | 67,823,756 |

Strip counts are balanced, but bytes are not: the 2012 AMIGACarb strips are
long flight lines, up to 44.7 MB each, so Mexico holds about half of the
bytes. The strips are whole natural records and are not tiled. About 60% of
all stored values are NaN (the area outside the swath inside each strip's
bounding rectangle). gate.py reports 54% on its sampled scan. Finite heights range from -5e-12 m (FP noise) to 66.59 m.
The manifest `sample_count` / `total_size_bytes` hold these realized values,
and `verify.sh` enforces them.

## Scripts

- `discover.sh`: reproduces the campaign selection (network; authoring only).
- `download.sh`: runs a HEAD identity check (size and ETag), then a resumable
  paced curl transfer (`-C -`, `--speed-limit 1024 --speed-time 120`, no
  `--max-time`). It checks size, the gzip trailer, a full decompression and
  the TIFF layout of every CHM member, then records SHA-256 in
  `download_plan.tsv`.
- `build.sh` / `verify.sh`: run locally only. `verify.sh` re-decodes with an
  independent TIFF reader, requires byte equality and recomputes the
  statistics in the float domain.

## Caveats

- **Width honesty.** Values mostly sit on a 0.01 m lattice up to about 60 m,
  which an int16 centimetre code could hold. The archive-native type is
  float32 with non-integer values (plus FP-noise values off the lattice), and
  the recipe emits it unchanged.
- **Strict v2.** Measured 2026-12-20 (`zlsim.py gate`): verdict STRONG, no
  redundant series. The nearest family is worldclim_tavg_10m (fdist 0.7385,
  d_bf 0.051, c_top3 0.39). BlueTopo 4 m elevation is at fdist 0.85 with
  best_bf 22.95 against 6.36 here. Own best_bf is 6.36 (top op
  `zl.tokenize_numeric_sorted`), the production gap is +0.42%, and the
  sampled mode share is 0.75 (mostly NaN), under the 0.80 fill threshold.
- **NaN share.** About 60% of the stored values are NaN outside the swath.
  This is inherent to the strip rasters and is kept bit-exact rather than
  cropped or filled.
- **Building heights.** Strips crossing developed land (e.g. Creamer's Field
  near Fairbanks) include building heights. This is the same product, so they
  are not filtered.
