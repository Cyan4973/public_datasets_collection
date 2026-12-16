# Geomorpho90m geomorphon landform classes (3 arc-second tiles, uint8)

Native uint8 geomorphon rasters from **Geomorpho90m** (Amatulli et al. 2020,
*Scientific Data* 7:162). Each 3-arc-second (~90 m) cell of the MERIT-DEM
holds the GRASS `r.geomorphon` landform class: 1 flat, 2 peak, 3 ridge,
4 shoulder, 5 spur, 6 slope, 7 hollow, 8 footslope, 9 valley, 10 pit, and 0
for nodata (ocean or no DEM). One sample is one whole 5x5-degree GeoTIFF tile:
6000 x 6000 cells, written row-major from north to south.

## Source and rights

- Files: the OpenTopography Community DataSpace `OTDS.012020.4326.1`
  (doi:10.5069/G91R6NPX), S3 prefix `dataspace/OTDS.012020.4326.1/raster/geom/`.
  It holds 57 `geom_90M_<block>.tar.gz` archives, one per 30x30-degree block.
  The ETags are placeholders, so the recipe pins sizes and the SHA-256
  values of the first accepted download (2026-12-16).
- License: **CC BY 4.0**, from the authors' PANGAEA record
  doi:10.1594/PANGAEA.899135. The record's abstract covers the 3 and 7.5
  arc-second WGS84 versions. The OpenTopography page lists "Use License: Not
  Provided", but it also names PANGAEA (7.5") and OpenTopography (3") as
  download repositories of the same dataset. Each tile's TIFF tags read
  `ImageDescription = "geom geomorphometry variable derived from MERIT-DEM -
  resolution 3 arc-seconds"` and `Artist = "Giuseppe Amatulli"`.
- Caveat: the input MERIT-DEM is itself CC BY-NC 4.0 / ODbL 1.0. This recipe
  relies on the authors' CC BY 4.0 grant for the derived Geomorpho90m layers.

## Scope

The recipe uses three mid-latitude blocks with strong and varied relief:

| block | covers | archive bytes |
|---|---|---|
| n30e060 | 30-60N, 60-90E: Pamir, Tien Shan, Tarim, Kazakh steppe | 224,589,551 |
| n30e090 | 30-60N, 90-120E: E Tibet, Sichuan, Mongolia, Baikal | 300,084,475 |
| n30w120 | 30-60N, 120-90W: Basin and Range, Rockies, Great Plains | 287,953,589 |

Every tile is decoded. A tile qualifies when at least 95% of its cells are
nonzero and no landform class covers more than 60% of it. This drops coastal
tiles (nodata) and uniformly flat plains (class 1). Qualifying tiles are
sorted by name; up to 24 are kept, evenly spaced over that order. With at
most 24 x 36 MB = 864 MB, output stays under the 1 GB cap. Tiles are never
cropped or sharded.

Out of scope: the 7.5-arc-second and Equi7 100 m versions, and the other 25
Geomorpho90m variables.

## Pipeline

- `download.sh`: resumable curl into `.part` files, with stall limits and no
  hard timeout. It checks each archive's pinned size and SHA-256,
  then runs `scripts/geom.py check-tar`. That check verifies the gzip CRC,
  that every member is named `geom_90M_<tile>.tif` inside its block, and that
  every member is a valid GeoTIFF whose decoded values all lie in 0..10.
  Zero-size self hard links in the tars are skipped. A rejected archive is
  kept as `.invalid` and re-checked on the next run, not re-downloaded.
- `build.sh`: `scripts/geom.py` streams the tar.gz files with gzip and
  tarfile (nothing is extracted to disk) and inflates the 6000 Deflate strips
  of each tile with zlib. It then applies the fill rule and selection, writes
  the selected tiles in a second pass (whose SHA-256 must match the first),
  the index, and `filtered/<id>/tile_stats.json` (per-tile histograms of every
  scanned tile).
- `verify.sh`: `scripts/verify_geom.py` is an independent IFD parser and
  strip inflater with a 256-bin Counter histogram. It re-derives every tile,
  re-applies the selection, and compares sample SHA-256, histograms, min/max
  and fill limits against its own results. It also requires at least 8
  landform classes per tile and checks the manifest totals.

Both decoders self-test on synthetic classic TIFF and BigTIFF files (SHORT,
LONG and LONG8 strip arrays, multi-row strips) before running. The builder's
decoder was checked against real members fetched in a 16 MB range probe of
each block.

## Probe facts (2026-12-16)

- `geom_90M_n30e060.tif`: classic TIFF, 6000 strips, PlanarConfiguration 2,
  tie point (60E, 35N), 0% nodata, largest class 40.7% (class 1). Classes
  1..10 = 14.67M/0.21M/2.06M/1.46M/2.88M/8.01M/2.67M/1.83M/2.14M/0.06M cells.
  zlib-9 ratio 0.275, xz 0.249 on the first 8 MB.
- `geom_90M_n30w120.tif`: 51% nodata (Pacific), so it is rejected.
  `geom_90M_n30w095.tif`: largest class 53.7%, so it qualifies.
- `geom_90M_n30e090.tif`: 0% nodata, largest class 41.9%.
