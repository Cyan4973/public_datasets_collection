# opentopography_ca21_bunds_sfm_metashape_laz_x_i32

Native LAS int32 **X record codes** of every point in 40 whole LAZ tiles of
one sUAS **structure-from-motion (photogrammetric) dense point cloud**: the
OpenTopography CA21_Bunds survey of the Southern San Andreas Fault from
Painted Canyon to Bombay Beach, CA (OT.092021.32611.1,
doi:10.5069/G94M92RG, CC BY 4.0). One little-endian int32 array per tile, in
stored point order.

## Source

- Bucket: anonymous MinIO `https://opentopography.s3.sdsc.edu/pc-bulk/`,
  prefix `CA21_Bunds/`. The listing (2026-12-23, one page, not truncated) has
  509 keys: 254 `.laz` tiles (96.65 GB), 254 `.lax` indexes and a tile-index
  zip. Every object has LastModified 2021-09-03. The ETags are all-zero MinIO
  placeholders, so there is no server-side content digest.
- Survey (DataCite): 15,773 sUAS photographs taken 2020-02-15 to 2020-02-18,
  about 40 km of fault strike, 0.5-0.7 km wide, 8.2 x 10^9 points.
  Processed in Agisoft Metashape (run `SSAF_v12cOT`). CRS: UTM 11N
  (EPSG:32611), ITRF2014 epoch 2020.1, ellipsoid heights.
- License: the DataCite record gives `rightsIdentifier = cc-by-4.0`
  ("Creative Commons Attribution 4.0 International"). `download.sh` fetches
  this record and checks it.

## Selection and scope

`scripts/select_tiles.py` makes a content-blind choice: every `.laz` key of
1-50 MB, which gives **all 40** tiles in that band (624,864,998 bytes). The
other 214 tiles are 52 MB to 1.3 GB full-interior tiles. Decoding them whole
with the pure-Python LASzip decoder would be too slow, and taking prefixes
would cut natural records.

**Honest scope:** the 1-50 MB band is mostly edge or partial tiles at the
ends and margins of the survey strip. The 40 tiles hold 52,792,775 points,
about 0.6 % of the survey's 8.2 x 10^9 points. They are spread along the
whole strike length (tile columns 0-57), but they are not survey-wide
coverage and not a random sample of interior terrain.

`sources.tsv` pins each tile's key, size, LastModified, URL, LAS header point
count, header X offset and header X min/max. `discover.sh` documents how
these were resolved: the listing plus a 4 KiB ranged GET of each header.

## Format and conversion

Every tile is LAS 1.2, compressed point data record format 2 with 3 extra
bytes (29-byte records), LASzip compressor 2 (point-wise chunked, 50,000-point
chunks, items POINT10 v2 + RGB12 v2 + BYTE v2), scale 0.001 on all axes,
generating software "Agisoft Metashape". The X offsets are whole kilometres
(589000-617000).

`build.sh` decodes each tile with the repository decoder
`tools/laz/laszip.py`, imported from `tools/laz/` and not copied. It
concatenates bytes 0..3 (X) of every record in stored order and writes them
unchanged as little-endian int32 to
`samples/<id>/ca21_sfm_x_code_i32/ellhts-<i>-<j>.bin`. No scale, offset,
sort or filtering is applied. Easting in metres = code x 0.001 + the tile's
`x_offset`, which `samples.jsonl` records with `x_scale`.

Tiles are about 0.5 km wide but the offsets are kilometre-aligned, so a
tile's codes lie in roughly 88,000-260,000 or 470,000-1,096,000. That needs
17-21 bits. The top int32 byte is always zero, but int32 is the native LAS
width.

Point order is Metashape's dense-cloud export order, not a lidar scan order.
The probe decodes show short runs of repeated codes at chunk starts, but the
overall mean run length is about 1.0. The order is depth-map/patch-wise
rather than scanline zig-zag.

## Checks

- `download.sh` checks exact size, LAS 1.2, PDRF 2 with the compression bit,
  29-byte records, scale 0.001, the Metashape software string, a LASzip VLR,
  and the pinned point count, X offset and X bounds. It records SHA-256 in
  `download_plan.tsv` and moves an invalid payload aside.
- `build.sh` checks the decoded count against the header, the 5 legacy
  points-by-return counts, and decoded X/Y/Z inside the header bounds with
  half a step of slack. It rejects a tile with fewer than 64 distinct codes
  or one code above 50 %, and writes `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-decodes every tile and re-extracts X another way
  (`struct.iter_unpack('<i25x')` per record), then byte-compares every
  sample. It checks that every `code*0.001 + x_offset` lies in the header X
  min/max, and that index sha256/min/max are computed on the stored int32.
  It also checks for stray files, the floors, the 1 GB cap, and the manifest
  `sample_count` / `total_size_bytes`.

## Realized scope

The build and verify of 2026-12-23 produced 40 samples, 52,792,775 int32
values and 211,171,100 bytes. Points per tile range from 106,904 to 4,101,181,
with a median of 1,043,089.5. Every tile's decoded count equals its header
count, and every code×0.001+offset lies inside the header X min/max. The
largest single-value share in any tile is 0.027 %.

## Novelty and gate results

The local 32-bit LAS coordinate families are all lidar:
`usgs_3dep_nc_geiger_laz_x_i32` (Geiger-mode airborne X),
`swisstopo_swisssurface3d_alps_las_z_i32`,
`noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32`, and the MOSAiC TLS Z. No
32-bit photogrammetric (SfM) point-coordinate family exists. One SfM
coordinate family is accepted, `megascenes_colmap_sfm_point_xyz_f64`. It is a
sparse COLMAP reconstruction stored as float64, not a dense Metashape cloud
stored as quantized int32 LAS codes, so it differs in width and in
representation. The only earlier
CA21_Bunds attempt, `opentopography_ca21_bunds_sfm_point_rgb_u8`, was the
per-point RGB at 8 bits. It was rejected as byte-redundant, and it is a
different field and width.

Z of the same tiles was screened at fdist 0.152 and is deliberately left
out, as are Y and every sibling axis.

The author ran a pre-gate: Strict v2 `zlsim.py gate` on 11 small decoded
tiles (3.0 M values). Verdict **OK**, no clone. The nearest families were:

| Family | fdist | d_bf |
|---|---|---|
| `tr_ood:co2_dry_20hz_f32` | 0.178 | 0.21 |
| ICOS co2 | 0.197 | 0.22 |
| NZ EMI nodal price | 0.202 | 0.23 |
| Geiger LAS X (tr_ood) | 0.210 | 0.085 |
| Geiger LAS X (local) | 0.214 | 0.118 |

Own ratio 2.64, top op `zl.delta_int`, production gap -3.5 %.

**Full 40-tile Strict v2 gate** (`zlsim.py gate`, 2026-12-23): verdict
**OK**, with no redundant series, no sibling clones, and no fill or
interleave warnings. Own ratio 2.728, top op `zl.delta_int`, production
geomean 2.600 (gap -3.9 %). On the full set the nearest neighbour is the
Geiger-mode lidar X family, and it is much closer than the 11-tile pre-gate
suggested:

| Family | fdist | d_bf | neighbour best_bf |
|---|---|---|---|
| `tr_ood:nc_geiger_anson_2016_x_i32` | 0.117 | 0.118 | 2.42 |
| local `usgs_3dep_nc_geiger_laz_x_i32` | 0.121 | 0.151 | 2.34 |
| AOMIC FreeSurfer face indices i32 | 0.185 | 0.97 | 7.17 |
| Smithsonian glTF triangle index u32 | 0.199 | 0.37 | 3.95 |
| `tr_ood:co2_dry_20hz_f32` | 0.219 | 0.18 | 3.27 |

Both families are LAS X codes, so their features are close. The Geiger
compressor still loses about 12-15 % on this material, so the pair is not
compression-equivalent and the gate does not flag it. The material is
nevertheless the same kind of quantity, a LAS easting code, from a different
sensor (passive camera SfM rather than lidar).
