# ARPA-I INSIGHTS Geiger-mode aerial lidar: per-point Intensity (uint16)

This recipe collects the native LAS `Intensity` field (unsigned 16-bit) of
every point in 68 complete L3 dissemination tiles of the ARPA-I INSIGHTS
lidar collection:
- what: Geiger-mode (single-photon APD array) airborne lidar, flown in June
  2025 over freeway corridors and urban areas of Salt Lake City and Denver;
- who: MIT Lincoln Laboratory, for the U.S. DOT ARPA-I programme;
- scope: 4 tiles from each of the 17 sorties;
- sample: one tile's intensity stream as a raw little-endian uint16 array, in
  stored point order.

## Source and license

- Bucket: `https://arpa-i-insights.s3.us-west-2.amazonaws.com/`, AWS Open
  Data, anonymous HTTPS, not requester-pays. The tiles are under
  `lidar/v1/data/<sortie>/Dissemination/L3_laz/*.copc.laz`: 82,429 tiles,
  861.0 GB, 17 sorties, listed 2026-12-21. Identical points are also
  published as uncompressed LAS 1.4 PDRF 3 in `L3_las/`, about 5.3x larger,
  in a different point order. This recipe does not use those files.
- License: CC BY 4.0, from two sources:
  - AWS Open Data Registry entry `arpa-i-insights.yaml`: "License: CC-BY-4.0".
  - Official documentation repository
    https://github.com/VolpeUSDOT/ARPA-I_INSIGHTS_Documentation: "**License:**
    CC-BY-4.0 (data), MIT (code)" and "Everything is public and requires no
    AWS credentials".
- Cite: Liu, Kuczynski, Gervin, McDaniel, Aldridge (2026), *INSIGHTS: a
  High-Density, Multi-Metropolitan-Scale Aerial LiDAR Dataset for
  Transportation Digital Twins*, arXiv:2612.17098, and the ARPA-I INSIGHTS
  Dataset (MIT Lincoln Laboratory / U.S. DOT ARPA-I).

## What the values are

The tiles are LAS 1.4, point data record format 7 (36-byte records). They
are COPC files written by PDAL and compressed with LASzip compressor 3
(POINT14 v3 + RGB14 v3, variable chunks). `Intensity` is the `<H` at record
offset 12. All other per-point fields are constant in every probed tile, and
none is emitted:

| Field | Value |
|---|---|
| return byte | 0x11 (return 1 of 1) |
| classification | 0 |
| flags, user data, scan angle, point source id | 0 |
| GPS time | 0.0 |
| RGB | 0 |

**The intensity lattice, as observed** (full decode of three tiles, plus
5-chunk probes of all 68 pinned tiles):
- The values are discrete levels. The lowest is 47, then 94, 140, 186, 233,
  279, 325, 372, ... Consecutive levels are 46 or 47 apart, in a repeating
  47, 46, 46, ... pattern; the mean step is about 46.37.
- Some levels occur as two adjacent integers, at the same places in every
  tile: 325/326, 464/465, 974/975, 1113/1114, ...
- Level gaps larger than one step occur only where a level is unoccupied in
  that tile.
- The closed form `round(k * 65535 / 1412)` proposed on the candidate card
  does **not** hold: most levels fail it.
- `scripts/lattice.py` encodes the empirical rule:
  - minimum 47;
  - each "site" is one value or two consecutive values;
  - the gap between the lowest values of consecutive sites is a whole number
    of levels, within ±2.5 of m × 46.37.
  The build and verify both enforce the rule. It is only a check: the values
  are never transformed.

The probe found 73 to 256 distinct values per tile, maxima from 3,107 to
11,405 (levels 67 to 246), and no value above 10% of a tile. The distribution
peaks around 2,300 to 3,000. The full build (all chunks of all 68 tiles,
2026-12-21) realized 79 to 289 distinct values per tile, maxima from 3,200
to 11,961 (top lattice level 69 to 258), per-tile means 1,201 to 3,871, and
a dominant-value share of 1.7% to 9.5%. Every point is a single return
(points-by-return = [N, 0, ...]), and bytes 14-35 of every record are
constant in every tile.

**Width honesty.** The information content is roughly 6 to 8 bits per value.
This is nevertheless the producer's native LAS uint16 field, and its scaling
is the producer's. The recipe applies no remap. The values use the high byte
(maxima up to 11,961), and the step is not a power of two, so this is not an
8-bit code times 256 or 257. The physical meaning of a level is not stated
in the public documentation. It is presumably a scaled photon-detection count
from the coincidence processing of the Geiger-mode receiver.

**Point order.** Points are emitted in stored order: COPC octree-node
(chunk) order as written by the producer, with points inside a node in their
stored order. This is the file's native order, not acquisition order.

## Selection

`discover.sh` documents how the tile list was resolved on 2026-12-21:
1. List the `L3_laz/` prefix of each of the 17 sorties with anonymous
   ListObjectsV2 (89 pages).
2. `scripts/select_tiles.py`: in each sortie, take the tiles of 6,000,000 to
   10,000,000 bytes, about 1.0 to 1.7 M points. This avoids the small edge
   tiles (some only 2-5 KB) and bounds the download. Sort them by key; the
   key runs X first, then Y, so the order runs along the corridor. Pick 4
   at evenly spaced positions. The number of eligible tiles per sortie
   ranges from 73 (I80P2) to 15,711 (DRCOG).
3. `scripts/probe_decode.py`: for every selected tile, range-request the
   header, the chunk table and five LASzip chunks, then decode them with
   `tools/laz/laszip.py`. The probe checks:
   - the LAS 1.4 / PDRF 7 / 36-byte layout;
   - the chunk-table point total against the header;
   - that the auxiliary bytes are constant;
   - the intensity lattice.
   68/68 passed and no tile was replaced. The report is `probe.tsv`. If a
   future re-run fails a tile, pass it to `select_tiles.py --exclude` and
   document it here; `build.sh` never skips a tile silently.

The pinned result is `sources.tsv`: sortie, key, size, S3 ETag,
LastModified, URL and header point count. It covers 68 tiles, 560,203,263
bytes and 91,450,784 points.

## Scripts

- `download.sh`: resumable curl (`-C -`, stall-based abort, retries) of the
  68 tiles into `downloads/<id>/tiles/`. `scripts/check_payload.py` checks
  each tile:
  - exact size;
  - single-part S3 ETag, which equals the MD5;
  - the LAS 1.4 / PDRF 7 / 36-byte header;
  - the `copc` and `laszip encoded` VLRs;
  - the pinned point count.
  An invalid tile is moved aside and the script fails. The SHA-256 of every
  tile goes to `downloads/<id>/download_plan.tsv`.
- `build.sh`: local only, multiprocess (`JOBS`, default min(16, cpus)).
  `scripts/build_intensity.py` decodes every chunk of every tile and checks
  the point count, the points-by-return counts and the X/Y/Z bounds against
  the header. It fails a tile in any of these cases:
  - fewer than 40 distinct values;
  - one value above 50%;
  - any value off the lattice.
  It writes:
  - `samples/<id>/insights_geiger_intensity_u16/<sortie>__<tile>.bin`;
  - `index/<id>/samples.jsonl`;
  - `filtered/<id>/ingest_stats.json`, with per-tile distinct counts,
    lattice sites, maxima, dominant value and auxiliary-byte constancy.
- `verify.sh`: `scripts/verify_intensity.py` re-decodes every tile and
  re-extracts Intensity through a different code path (`struct` per record,
  where the build uses byte slicing). It byte-compares every sample and
  re-checks the lattice. It also checks the index fields, sha256/min/max,
  stray files, the floors, the 1 GB cap and the manifest totals.

Realized output (build + verify + gate passed 2026-12-21): 68 samples, 91,450,784 uint16 values, 182,901,568 bytes.
Samples range from 0.97 M to 1.63 M values; the median is about 1.38 M.

## Relation to other recipes

- **Other lidar intensity u16 families** are linear-mode sensors with
  quasi-continuous intensity:
  - `dc_lidar_2015_intensity_u16`: 0..255 only;
  - `ign_lidarhd_terrainmapper_intensity_u16`: Leica TerrainMapper;
  - `noaa_ngs_potomac_topobathy_vq880g_intensity_u16`: Riegl VQ-880-G,
    thousands of distinct values across 0..65535.
  This recipe is a Geiger-mode receiver with a discrete lattice of at most
  about 250 levels, a different value regime.
- **`usgs_3dep_nc_geiger_laz_x_i32`** is the only other Geiger-mode lidar
  family. It is a different source (USGS 3DEP North Carolina, 2016) and a
  different quantity (X coordinates, 32-bit).
- **Strict v2.** An early gate on three fully decoded tiles (I70E, SLC,
  DRCOG) found no clone. The nearest family was
  `pra_f4_307khz_mb_u16` (Voyager PRA), at fdist 0.335. None of the lidar
  intensity families was among the 10 nearest.
