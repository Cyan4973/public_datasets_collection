# CTrees California 2020 sub-metre tree canopy height (uint8, height x 2.5)

Native uint8 tree canopy height codes at 0.6 m from the CTrees California
2020 map, a U-Net applied to 2020 NAIP aerial imagery and trained with
airborne lidar (Wagner et al., RSE 2024). Each sample is one whole NAIP
quarter-quad tile (about 9,400-10,150 x 12,200-12,450 pixels), decoded from
the producer's Cloud-Optimized GeoTIFF and emitted unchanged as a row-major
raw uint8 raster.

- Height in metres = code / 2.5 (README.txt and GDAL metadata
  `SCALE_FACTOR=2.5`). The scale is documented, **not applied**.
- Code 0 = no tree / ground (a real measurement, kept).
- Code 255 = `GDAL_NODATA` (a thin collar outside the image footprint,
  1.14-1.20% of each tile in the build). Kept in place, never remapped.

## Source and license

- Bucket: `s3://ctrees-tree-height-ca-2020/v1/`, read over anonymous HTTPS
  at `https://ctrees-tree-height-ca-2020.s3.us-west-2.amazonaws.com/`.
  It holds 11,076 COGs (345.2 GB, listing taken 2026-11-29, all objects
  LastModified 2024-04-16).
- License: CC BY 4.0. The AWS Open Data registry entry
  (`awslabs/open-data-registry/datasets/ctrees-california-vhr-tree-height.yaml`)
  says `License: https://creativecommons.org/licenses/by/4.0/`.
- Required attribution: Fabien H. Wagner, Sophia Roberts, Alison L. Ritz,
  Griffin Carter, Ricardo Dalagnol, Samuel Favrichon, Mayumi C.M. Hirye,
  Martin Brandt, Philippe Ciais, Sassan Saatchi, *Sub-meter tree height
  mapping of California using aerial images and LiDAR-informed U-Net model*,
  Remote Sensing of Environment, 2024,
  https://doi.org/10.1016/j.rse.2024.114099.

## Selection (cap-limited)

Each whole tile is 114-126 MB raw, and the protocol forbids tiling or
cropping natural records. Seven tiles (850,051,200 bytes) is therefore the
most that fits under the 1,000,000,000-byte cap; an eighth tile would exceed
it. The sample count is limited by the cap, not by the source, which offers
11,076 tiles.

One forest-dominated tile per California forest region. Each was chosen among
the largest compressed objects (73-92 MB) of its 1x1-degree block, because a
large compressed size means dense canopy. Each choice was then checked
through its header and its smallest overview. Low-cover desert, farmland and
urban tiles are excluded so that the family stays one material: forest
canopy height.

| NAIP tile | region | pixels (W x H) | COG bytes |
|---|---|---|---|
| m_3611817_ne (2020-08-05) | southern Sierra, Kings Canyon giant sequoia | 10150 x 12350 | 86,635,880 |
| m_3711936_nw (2020-08-05) | south-central Sierra, Sierra NF | 10150 x 12430 | 92,468,967 |
| m_3712255_ne (2020-05-27) | central coast, Santa Cruz Mtns redwood | 9960 x 12250 | 73,470,729 |
| m_3812046_se (2020-07-24) | central Sierra, Stanislaus | 10060 x 12440 | 87,365,192 |
| m_3912017_sw (2020-07-10) | northern Sierra, Plumas | 9810 x 12370 | 85,121,850 |
| m_4112337_ne (2020-07-10) | Klamath Mountains | 9360 x 12220 | 81,412,318 |
| m_4112416_sw (2020-07-11) | north coast, Smith River redwood | 9410 x 12290 | 79,095,633 |

Realized statistics from the full build (the earlier overview probes
under-estimated nodata at about 0.6% and maxima at 147-188):

| NAIP tile | zeros | nodata (255) | distinct codes | max valid code | mean height |
|---|---|---|---|---|---|
| m_3611817_ne | 4.6% | 1.15% | 187 | 185 (74 m) | 12.9 m |
| m_3711936_nw | 0.6% | 1.14% | 163 | 161 (64 m) | 12.6 m |
| m_3712255_ne | 0.7% | 1.16% | 179 | 177 (71 m) | 22.4 m |
| m_3812046_se | 2.9% | 1.15% | 182 | 180 (72 m) | 14.9 m |
| m_3912017_sw | 1.0% | 1.17% | 168 | 166 (66 m) | 16.0 m |
| m_4112337_ne | 0.6% | 1.20% | 177 | 175 (70 m) | 17.0 m |
| m_4112416_sw | 1.5% | 1.20% | 214 | 212 (85 m) | 29.6 m |

The most frequent single code is at most 8.3% of a tile, so no tile is
dominated by one value.

Exact keys, sizes, ETags and dimensions are pinned in `sources.tsv`.

## Scripts

- `download.sh`: fetches the 7 pinned objects (585,570,569 bytes).
  - Before any transfer, a HEAD request must match the pinned size and ETag.
  - Transfers are resumable: `curl -C - --retry 10 --speed-limit 1024
    --speed-time 120` into `.part` files, with no `--max-time`.
  - After transfer, each file must match the exact size and the recomputed
    single-part multipart ETag (`md5(md5(file))-1`).
  - It must also pass the COG layout check (`ctrees_cog.py check-header`):
    BigTIFF magic 43, IFD0 dimensions, uint8, LZW, predictor 2, 512x512 tiles,
    `GDAL_NODATA` 255, `SCALE_FACTOR` 2.5, overview IFDs, GDAL block
    leader/trailer, and LZW decode of the first and last tile.
  - SHA-256 of each file is recorded in
    `downloads/<id>/download_plan.tsv`.
- `build.sh`: runs the self-test, then decodes IFD 0 of each tile in
  parallel and writes `samples/<id>/tree_height_x2p5_u8/<naip_name>.bin`
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
  - Decoding has four steps: BigTIFF parse, TIFF-LZW (MSB-first codes,
    early change), predictor-2 undo per 512-byte tile row (mod 256), and
    cropping the edge-tile padding.
  - It runs at about 5 Mpx/s per process, so roughly 25-60 s per tile.
- `verify.sh`: runs the self-test again, then:
  - re-decodes every tile and requires byte equality with the samples;
  - re-decodes 24 tiles per image, all four corner tiles included, with an
    independent bit-serial prefix/suffix LZW decoder and a plain-loop
    predictor;
  - re-checks SHA-256s, index fields, manifest totals, the nodata policy and
    degeneracy.
- `scripts/ctrees_cog.py`: the pure-stdlib decoder and the build, verify and
  self-test code. The self-test covers:
  - synthetic LZW streams (KwKwK, clear codes, 12-bit codes);
  - a known early-change vector;
  - predictor round trips;
  - synthetic GDAL-style BigTIFF COGs with edge tiles, leaders/trailers and
    an overview;
  - rejection of a corrupt leader.

Build and verify fail if any tile has more than 5% nodata, more than 60%
zeros, fewer than 50 distinct codes, or a mean valid code below 10, or if any
two rasters are duplicates.

## Caveats

- Model-derived product: the values are U-Net predictions, not direct lidar
  measurements. They are the product's native stored codes, not a local remap.
- Only 7 samples, because of the 1 GB cap (see above).
- The tiles mix UTM zones 10N and 11N. This changes only the grid, not the
  quantity or the encoding.
