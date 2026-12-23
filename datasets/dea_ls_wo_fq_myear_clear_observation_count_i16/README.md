# DEA Water Observations Statistics, multi-year summary (ga_ls_wo_fq_myear_3 v2.1.0): clear observation count, int16

This recipe collects full-resolution 30 m grids of the **clear observation
count** (`count_clear` band) from Geoscience Australia's Digital Earth
Australia (DEA) product **ga_ls_wo_fq_myear_3** (Water Observations
Statistics, Landsat, Collection 3, multi-year summary), dataset version
**2.1.0**, period **1987--P39Y** (1987-01-01 to 2025-12-31).

For each pixel, `count_clear` is the number of Landsat 5 TM / 7 ETM+ / 8-9 OLI
observations in which the pixel was clearly seen: not masked as cloud, cloud
shadow, terrain shadow, saturated or non-contiguous. DEA documents it as
"Clear Count: how many times an area could be clearly seen", stored as int16
with no-data -999. The field is piecewise smooth, following cloud climatology
and terrain. It steps sharply where neighbouring Landsat paths overlap and the
revisit doubles, and it varies at pixel level with per-scene masks. In the
selected tiles, counts run from 0 to about 1,850, and overview medians run
from 498 to 1,281.

There is one primary series, `dea_wo_fq_myear_clear_observation_count_i16`.
Each sample is one complete 96 km DEA Collection 3 summary tile: IFD0 of
`<tile>_count_clear.tif`, 3200 x 3200 int16, GDA94 / Australian Albers
(EPSG:3577), written row-major (y, x) as little-endian int16.

## How it differs from `dea_ls_wo_fq_myear_water_observation_frequency_f32`

The accepted f32 recipe comes from the same DEA product line, but the two do
not overlap in files, release, quantity or width:

| | this recipe | `..._water_observation_frequency_f32` |
|---|---|---|
| release | v2.1.0, period 1987--P39Y (Landsat 5/7/8/9, to 2025) | v1.6.0, period 1986--P35Y (Landsat 5/7/8, to 2020) |
| files | `*_count_clear.tif` | `*_frequency.tif` (count_clear explicitly not downloaded) |
| quantity | integer count of clear observations | ratio count_wet / count_clear in [0, 1] |
| width | native int16 | native float32 |
| tiles | 40 mainland tiles away from the coverage edge | 24 coastal land-water mosaic tiles |

The `count_wet` and `frequency` bands of v2.1.0 are not downloaded.
`measurement_type = optical_clear_observation_count_raster` is new to the
corpus. The nearest existing types are acquisition-date and shot-count
rasters (ArcticDEM maxdate, LOLA shot counts).

## Scope

- 40 tiles, 40 samples, 409,600,000 values, **819,200,000 bytes** of primary
  output (each grid is exactly 20,480,000 bytes).
- Download: **338,636,271 bytes** of COGs, plus 40 `.sha1` sidecars and 40
  `stac-item.json` files of a few kB each.
- The population is 819 tiles passing the screen (of 1,037). 40 tiles keeps
  output under the 1 GB cap with headroom, and spreads them across the
  continent.

## Selection rule (`scripts/discover.sh`, `scripts/select_plan.py`, run 2026-12-22)

The population is every `1987--P39Y` `*_count_clear.tif` key in
`derivative/ga_ls_wo_fq_myear_3/2-1-0/` (1,037 tiles), sorted by key. The
odc-metadata geometry is the whole tile bbox, so it cannot screen out nodata.
The screen is therefore content-based: it uses the 200x200 IFD4 overview
decoded from a 64 KiB range prefix of each COG, plus a separate range fetch of
that overview tile for 63 files where it lies beyond the prefix.
`screen.tsv` records the outcome and overview statistics for **every** key.

| step | rule | rejected |
|---|---|---|
| 1 nodata | no -999 pixel in the 200x200 overview | 13 (`reject_overview_nodata`) |
| 2 interior | all 8 neighbouring tiles exist and pass step 1 | 194 (`reject_not_interior`) |
| 3 counts | overview median count >= 400 | 11 (`reject_low_median`) |
| 4 stride | of the 819 passing keys, take positions floor(i*819/40), i = 0..39 | 779 (`pass_not_strided`) |

Why each rule is there:

- **Steps 1-2.** The overviews are GDAL **average**-resampled. A probe of
  x40y35 matched 2x2 means for 87% of overview-1 pixels, against 19% for
  nearest. Averaging ignores nodata, so an overview pixel is -999 only when
  its whole 16x16 block is -999, and partial nodata could hide in a block.
  In this product, nodata occurs only outside the Landsat footprint, beyond
  the coast (ocean near the coast has ordinary counts). Requiring all 8
  neighbours to be nodata-free as well puts each selected tile at least one
  96 km tile inside the edge of the footprint. As a backstop, download.sh,
  build and verify all decode the full grid and fail on any -999.
- **Step 3.** This keeps every sample in the range above 255 and drops
  persistently cloudy tiles. In practice only 11 tiles fail it, in the cloudy
  north-east and south-east.
- **Step 4.** The even stride over key order (x, then y) spreads the tiles
  across the continent and its cloud climatologies. Approximate tile centres
  (inverse EPSG:3577 of the tile centre):

  x27y41 25.9S 114.0E, x29y42 25.3S 116.0E, x31y33 33.1S 116.9E,
  x32y38 29.0S 118.5E, x33y41 26.5S 119.8E, x34y46 22.3S 121.2E,
  x35y49 19.8S 122.3E, x36y50 19.0S 123.3E, x37y49 19.9S 124.2E,
  x38y49 20.0S 125.1E, x39y48 20.9S 126.0E, x40y48 20.9S 126.9E,
  x41y48 20.9S 127.8E, x42y49 20.1S 128.8E, x43y49 20.1S 129.7E,
  x44y50 19.3S 130.6E, x45y47 21.9S 131.5E, x46y45 23.6S 132.5E,
  x47y41 27.0S 133.5E, x48y38 29.6S 134.5E, x48y58 12.3S 134.2E,
  x49y52 17.5S 135.2E, x50y46 22.7S 136.2E, x51y38 29.5S 137.5E,
  x52y36 31.1S 138.6E, x53y33 33.7S 139.8E, x54y30 36.2S 141.1E,
  x54y50 19.1S 139.8E, x55y46 22.4S 140.9E, x56y41 26.6S 142.3E,
  x57y35 31.7S 143.8E, x57y55 14.5S 142.1E, x58y43 24.8S 144.0E,
  x59y27 38.4S 146.7E, x59y49 19.6S 144.4E, x60y44 23.8S 145.8E,
  x61y40 27.1S 147.2E, x62y37 29.5S 148.6E, x63y42 25.2S 148.9E,
  x65y35 30.8S 151.9E.

  These centres cover the Pilbara, Kimberley, Gascoyne and WA wheatbelt; the
  Great Sandy, Tanami and Simpson deserts; Arnhem Land and Cape York; and
  outback SA, central and western QLD, the NSW tablelands, the Wimmera and
  Gippsland. A few tiles touch inland lakes or a coastline, and those pixels
  carry ordinary counts.

Zero counts are a producer value (the pixel was never clearly seen in 39
years) and are kept like any other value. They are not -999 nodata. At full
resolution they form a distinct class. Pixels with counts 1..400 are rare
(< 0.5% of x65y35 and x52y36), while zero shares are much higher. The zeros
are therefore pixels masked in every scene, most plausibly by the static
WOfS terrain/high-slope masks in steep country; this cause is inferred, not
confirmed against producer documentation. They are scattered at pixel scale
along escarpments and gorges, not in contiguous blocks. Realized zero share
per tile (index field `zero_share`): median 0.08%. Five tiles are above 8%:
x65y35 28.7% (New England escarpment), x63y42 10.9%, x52y36 10.8%
(Flinders Ranges), x46y45 10.0% and x59y27 8.7% (Gippsland ranges). The 200x200 overviews used for screening are
averages, so they hid most of this: for x65y35 they showed only 3.6%. The
dominant-value limits (≤ 50% of the grid, ≤ 80% per 800-row band; realized
maximum 28.7% and 36.8%) bound this class.

## Pipeline

1. `download.sh`: validate the pinned plan, then fetch each tile's `.sha1`
   sidecar and `stac-item.json` and the COG (resumable `curl -C -` with a
   stall-based speed limit, no `--max-time` on the COGs). Check size, SHA-1
   (pinned and sidecar), TIFF magic, STAC product/version/maturity/region/
   period/EPSG/shape and the exact IFD0 layout. Then decode every IFD0 and
   require no -999 and counts in 0..15000.
2. `build.sh`: run the decoder self-test (`scripts/selftest_decoder.py`:
   synthetic Deflate + predictor-2 int16 TIFFs, including partial tiles,
   -999, int16 extremes, modular wrap, and rejection of predictor 1, unsigned
   samples, SHORT tile tables and BigTIFF). Then `scripts/build_samples.py`
   decodes each COG with `scripts/wocount_cog.py`, applies the value policy
   and writes `samples/<id>/<series>/<tile>.i16`, the index and
   `filtered/<id>/ingest_stats.json`.
3. `verify.sh`: `scripts/verify_samples.py` re-decodes each COG with a
   separately written decoder (own IFD walk, signed running sum wrapped to
   int16). It requires byte equality and the 3200x3200 shape, re-applies the
   value policy, and checks index fields, min/max/median, duplicates and the
   manifest counts.

Value policy, identical in build and verify: no -999 and no negative value,
max <= 5000, >= 100 distinct values, dominant value <= 50% of the grid and
<= 80% of each 800-row band, >= 50% of counts above 255, no duplicate grids.

## License

CC BY 4.0. The DEA Knowledge Hub product page states "© Commonwealth of
Australia (Geoscience Australia)" and "Released under Creative Commons
Attribution 4.0 International Licence" (product DOI 10.26186/150573; data
citation Mueller, N. 2022, https://dx.doi.org/10.26186/146091). The objects
are in the anonymous AWS Open Data bucket `dea-public-data`.

## Re-running discovery

`bash scripts/discover.sh /tmp/somewhere` re-lists the bucket, range-reads the
64 KiB prefixes, and rewrites `screen.tsv` and `sources.tsv`. It is not part
of the download/build path.
