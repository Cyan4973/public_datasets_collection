# worldbank_len_dmsp_ols_night_vis_u8

DMSP F18 Operational Linescan System (OLS) night-time **low-light visible
(photomultiplier-tube) digital numbers**, native 6-bit DN 0-63 stored as
uint8, from 12 whole nightly orbit segments of 2013 in the World Bank
**Light Every Night** archive (`s3://globalnightlight`). NOAA NCEI supplies
the OIS ("OLS Interleaved Smooth") orbit data, and the University of Michigan
regridded it to 30-arcsec cloud-optimized GeoTIFFs.

One sample is every valid (non-255) pixel of one segment's full-resolution
grid, in row-major order. The build realizes 54,565,471-91,479,085 values per
segment and 887,382,240 values (bytes) in total; every segment uses all 64 DN
and its most common DN covers 7.0-13.4% of pixels.

## Source and license

- Registry: <https://registry.opendata.aws/wb-light-every-night/>. The YAML
  lists `License: [World Bank Open Database License (ODbL)](https://creativecommons.org/licenses/by/4.0/)`:
  the label says ODbL, but the link is the CC BY 4.0 legal code.
- World Bank dataset terms
  (<https://www.worldbank.org/ext/en/legal/terms-conditions/datasets>):
  "Unless specifically labeled otherwise, these Datasets are provided to you
  under a Creative Commons Attribution 4.0 International License (CC BY 4.0)".
  This recipe follows CC BY 4.0, with attribution to World Bank / NOAA NCEI /
  University of Michigan. The underlying DMSP data come from the US government
  (NOAA NCEI).
- File layout README:
  <https://worldbank.github.io/OpenNightLights/wb-light-every-night-readme.html>.
  It describes `.vis.co.tif` as "visible nighttime imagery ... Data range:
  [0, 63]; No-data value: 255; Data type: byte; Units: Digital Number".

## Selection rule (`scripts/select_segments.py`, discovery only)

1. List all 5,145 `F182013/*.night.OIS.vis.co.tif` objects (ListObjectsV2).
2. For month m, take the segments that start on 2013-m-15 at or after
   `2*(m-1)` h UTC, in time order. A night segment covers a band about 100°
   wide that moves about 25° west per orbit, so rotating the start hour
   spreads the 12 segments over all longitudes: the grid west edges are
   −160, 168, 159, 152, 126, 97, 61, 48, −3, −82, −116 and −151°. Using the
   15th makes the lunar age drift from 3 days (January) to 13 days (December).
3. Probe each candidate with one 256 KiB range GET. Decode overview IFD 5
   (1/32 resolution, nearest-neighbour: it contains only values 0..63 and 255).
   Accept the first candidate with an estimated mode share ≤ 0.30 and an
   estimated 40-95 M valid pixels. All 12 first candidates passed; their
   estimated mode share is 0.07-0.14. The log is in `selection_log.tsv`.
4. Pin the key, size, ETag (single-part, = MD5), LastModified, IFD0 size and
   grid corner in `sources.tsv`.

The 12 segments together are 353,305,788 bytes of downloads. The sample
count is limited by the 1 GB cap: a second segment per month would exceed it.
Segments are never cropped or tiled.

## Decode

The files are classic little-endian TIFFs written by IDL with a GDAL COG
layout. IFD 0 has 256×256 tiles, LZW compression, predictor 1, uint8, one
band and a pixel size of 1/120°. IFDs 1-6 are overviews with 128×128 tiles.
`scripts/dmsp_cog.py` is pure stdlib. It LZW-decodes every IFD0 tile (TIFF
early-change), clips edge tiles to W×H, and drops 255. The decoders stop once a
tile reaches 65,536 bytes and then require EOI at the current code width or the
width before the last increment (optionally after a Clear). libtiff, which GDAL
uses, writes EOI at the old width when the last data code reaches the
early-change threshold. This was found on F18201302150207 tile 74, which made
the first download attempt fail its layout check. Self-tests cover both
trailer forms.

- **Edge-tile padding is 0, not 255.** Without clipping, fake DN 0 values
  would leak into the stream. The self-test reproduces this padding.
- There is no GDAL_NODATA tag. The value 255 comes from the README.
- Probe cross-check on real data (segment F18201308151404): six data-rich
  IFD0 tiles fetched by range decoded identically with the fast decoder and
  the bit-serial reference decoder. Each matched the GDAL-written IFD 1
  overview at (2r, 2c) on 16384/16384 pixels. These tiles lay in the
  north-west of the grid. On whole segments, (2r, 2c) agreed on only 83% of
  pixels, because the grids have odd sizes. With an overview of
  (n+1)/2 pixels, GDAL's legacy nearest index `int(0.5 + i*n/((n+1)/2))`
  drifts from 2i to 2i−1 about half-way across. Verify uses that index and
  requires **exact** agreement over the whole IFD 1 overview. All 12 segments
  match: 0 mismatches over 13.6-22.9 M non-fill overview pixels each. The
  overview was written by GDAL when the COG was made, so it is an
  independent upstream decode of the same raster.

## Caveats

- Nearest-neighbour regridding: at high latitude and near swath edges, one
  OLS pixel fills several adjacent grid cells, which produces repeated
  values. This is regridding structure, not interpolation: no new DN values
  are created.
- The DN are uncalibrated. On-board gain follows lunar illumination, and
  that behaviour is part of the instrument's regime.
- Row boundaries are not marked in the valid-pixel stream. The grid shape and
  the fill count are recorded per sample in `samples.jsonl`.
- Single-value check: build and verify fail any sample whose most common DN
  covers more than 35% of its pixels.

## Scripts

- `download.sh`: per file, HEAD size/ETag pin → resumable curl (`-C -`,
  stall-based `--speed-limit`/`--speed-time`) → size + MD5 + layout check →
  SHA-256 in `download_plan.tsv`.
- `build.sh`: self-test, then decode → `samples/<id>/dmsp_f18_2013_ols_vis_dn_u8/<segment>.bin`
  and `index/<id>/samples.jsonl`.
- `verify.sh`: self-test, then an independent full-grid re-derivation and
  byte equality, a reference-decoder check on 24 tiles, the IFD1 overview
  agreement check, the value bound 0..63, non-degeneracy checks, and
  index/manifest totals.
- Logs are written to `$DATA_DIR/logs/worldbank_len_dmsp_ols_night_vis_u8/`.
