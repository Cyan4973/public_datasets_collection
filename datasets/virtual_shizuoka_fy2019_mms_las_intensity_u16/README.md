# Virtual Shizuoka FY2019 MMS LAS per-point return intensity (uint16)

Native 16-bit laser-return intensity of every point in 30 tiles of the
**FY2019 vehicle-mounted mobile mapping system (MMS) "Ground" point cloud** of
[Virtual Shizuoka](https://registry.opendata.aws/virtual-shizuoka/)
(Southeast Mt. Fuji and Eastern Izu Peninsula, Shizuoka Prefecture, Japan).
One raw little-endian `uint16` array per tile, in the LAS file's stored point
order.

## Attribution and license

Data: **VIRTUAL SHIZUOKA 3D point cloud data**, Shizuoka Prefecture, distributed
by AIGID (Association for Promotion of Infrastructure Geospatial Information
Distribution) through the AWS Open Data bucket `s3://virtual-shizuoka`.

License evidence:
- AIGID README (<https://github.com/aigidjp/opendata_virtualshizuoka/blob/main/README.md>):
  "The datasets of Virtual Shizuoka is distributed a dual license: CC-BY 4.0 and ODbL."
- AWS Open Data Registry entry (`awslabs/open-data-registry`, `datasets/virtual_shizuoka.yaml`):
  `License: "Creative Commons Attribution 4.0 International (CC-BY 4.0) and Open Data Commons Open Database License (ODbL)"`.

This recipe uses the CC BY 4.0 option. Credit AIGID / Virtual Shizuoka when
redistributing derived material.

## Source and selection

- Bucket objects: `2019/MMS/Ground/08/<grid50000>/<nn>/<grid500>.zip`. Each zip holds
  exactly one deflated `<grid500>.las` (LAS 1.2, point data record format 3,
  34-byte records, EPSG:6676). One National Basic Map Grid level-500 tile (a
  400 m x 300 m map sheet) is the natural record.
- 2019/MMS holds 1,795 zips (1.56 TB; median 746 MB zipped, so most tiles are
  far too large). The recipe keeps the **52 zips of 40-110 MB**, sorts them by key
  and takes 30 evenly spaced ones (indices `round(i*51/29)`): sheets ME 1, MF 1,
  NE 8, NF 8, OE 3, OF 9. Tiles in this band are typically map sheets crossed
  by only part of a road corridor; each tile is still taken whole.
- Pinned in `sources.tsv`: key, URL, size, S3 multipart ETag, member CRC-32 and
  size, offset_to_point_data, header point count, LAS generating software
  (27 'TerraScan', 3 'LAS Tool' with system identifier 'Aero Asahi Corp.').
  `discover.sh` plus `scripts/select_tiles.py` re-derive it from an anonymous
  ListObjectsV2 listing and 1 MiB head / 64 KiB tail range reads.
- Homogeneity check (build phase, 7 tiles incl. all 3 'LAS Tool' ones): the
  intensity distributions match across both processing chains (approx. 5th /
  50th / 95th percentiles 9-14k / 17-18k / 22-26k). Point source IDs are 1-5
  per-pass run IDs per tile (e.g. 141/149, 31/32, 78/88), consistent with
  one survey campaign driven in passes. They are not stored.
- Download: 2,304,955,810 bytes. Output: 156,531,946 points, 313,063,892 bytes,
  2.41M-7.41M points per tile (median about 4.9M).

## What is collected

Only the LAS `Intensity` field (uint16 LE at record offset 12), copied
unchanged: every point, every class and return, no sorting, clipping or
rescaling. Zeros (0-20% of points in probed prefixes) and the saturation code
65535 (rare, seen in some tiles) are native values and are kept. Their counts
are reported per tile in the index.

Excluded on purpose:
- RGB: stored as 8-bit values shifted left by 8, so the low byte is always 0
  and the 16-bit width is hollow.
- XYZ, GPS time, classification, return numbers: separate quantities and
  families.
- FY2020 and FY2021 MMS: FY2021 uses another sensor layout (36-byte records,
  8-bit intensity times 255). FY2020 is left out to keep a single campaign.
- LP (airborne), ALB (bathymetric) and Grid products.

Point order: the stored order is the acquisition scan sequence. GPS time is
mostly ascending but jumps back where drive passes or scanner heads are merged
(13 of 52 probed prefixes are not monotone).

## Scripts

- `download.sh`: resumable curl (`-C -`, stall-based abort) into `.part`,
  then rename. Each zip is validated on size, the S3 multipart ETag recomputed
  from 16 MiB parts, a single deflated member with the pinned size and CRC-32
  (full inflate), and the LAS 1.2 / PDRF 3 / 34-byte / point-count header.
  SHA-256 goes into `download_inventory.tsv` and must match the value pinned
  in `sources.tsv` (pinned after the first fetch on 2026-12-24).
- `build.sh`: streams each member through `zipfile` in 65,536-record chunks and
  slices bytes 12..13 of every record. Regime guards per tile: at least 500
  distinct values, max at least 10,000, at most 50% of nonzero values on the
  x255/x256 lattice, zero share at most 60%, no nonzero level above 5%. Writes
  `samples/<id>/mms_intensity_u16/<grid500>.bin`, `index/<id>/samples.jsonl`
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent code path. It parses the zip local header by hand,
  raw-inflates with `zlib` (checking CRC-32 and length), extracts with
  `struct.iter_unpack`, byte-compares every sample, recomputes every index
  field, checks the manifest totals, and rejects constant, mode-dominated
  (share of 0.8 or more) or duplicate samples. It also enforces the floors and
  the 1 GB cap.

Pure Python standard library, no LASzip needed (the LAS inside each zip is
uncompressed).

## Novelty

There are 16-bit lidar intensity families from other platforms:
airborne linear-mode (`dc_lidar_2015_intensity_u16`,
`ign_lidarhd_terrainmapper_intensity_u16`), airborne Geiger-mode
(`arpa_i_insights_geiger_lidar_point_intensity_u16`) and airborne topobathy
(`noaa_ngs_potomac_topobathy_vq880g_intensity_u16`). None comes from a
vehicle-mounted mobile mapping scanner, whose short, fast-varying ranges along
road corridors give a different intensity process from nadir airborne scans.
On 70k-point prefixes of all 52 band tiles, a preliminary Strict v2 gate gave
verdict OK. The nearest family was `aswf_openexr_rgb_half_f16_interleaved`
(fdist 0.177, d_bf 0.19). The LAS intensity families were not among the
nearest neighbours.
