# NOAA NGS 2019 USVI topobathy LAS Z int32 development

## Outcome

Accepted `noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32`. The family is the stored signed int32 **Z** record field of every point in 60 complete COPC tiles from NOAA Digital Coast project 9413, "2019 NOAA NGS Topobathy Lidar: U.S. Virgin Islands". Leading Edge Geomatics flew it with a Riegl VQ-880-G II green+NIR topobathymetric lidar between January 20 and June 2, 2019, and NOAA OCM repackaged it as LAS 1.4 PDRF 6 COPC on GEOID18.

**Novelty:** `new_content_same_modality`. The quantity (a LAS Z code) already exists at 32 bits in `swisstopo_swisssurface3d_alps_las_z_i32`, and LAS int32 X exists in `usgs_3dep_nc_geiger_laz_x_i32`. This recipe brings a different regime and is the first topobathy LAS Z at any width:
- green-laser topobathy over clear Caribbean water, seafloor and island terrain;
- signed codes centred by OCM's per-tile midpoint offset;
- COPC octree order.

The other NOAA COPC recipes take different projects and fields: Potomac 8727 intensity u16, Maine 10423 classification u8, Blue Hill Bay 8526 gps_time f64 and Hawaii 9635 gps_time f64.

## Source and rights

- **Source:** the anonymous NOAA NODD bucket `noaa-nos-coastal-lidar-pds`, prefix `laz/geoid18/9413/`; InPort item 65631.
  - 2,377 keys, of which 1,179 are `.copc.laz` tiles (103.7 GB): 665 in vi_block_A and 514 in vi_block_B.
  - Objects LastModified 2026-05-19.
- **Pinning:** per-tile key, size, S3 ETag, header point count and header Z offset are in `sources.tsv`. The metadata XML is pinned by size and SHA-256 (`9406ec22…7817`).
- **License:** the AWS Open Data Registry entry `noaa-coastal-lidar.yaml` for this bucket says: "NOAA data disseminated through NODD are open to the public and can be used as desired."
  - Attribution is requested, and no endorsement may be implied.
  - The pinned ISO 19115 metadata states "Access Constraints: None". Its use constraints are accuracy and temporal-change disclaimers only.
  - The data are a US Government work.
- **Safety:** elevation point clouds, no personal data, and no credentials in any script.

## Shape and conversion

- **Natural record:** one complete 1 km COPC tile (`vi_block_{A,B}/<date>_<E>e_<N>n.copc.laz`). One sample is one tile's full Z array.
- **Decode:** `tools/laz/laszip.py`, imported from the repository. Bytes 8..11 of every 30-byte PDRF-6 record are copied unchanged into a little-endian int32 array in stored chunk order. No scale, offset, sort or filter is applied.
- **Height:** in metres, `Z × 0.01 + z_offset`. The per-tile offset (96.24–302.27 m) and the scale (0.01) are stored in `samples.jsonl` as metadata.
- **Selection is content-blind.**
  - A 4–20 MB size band keeps 178 of the 1,179 tiles.
  - Sixty are taken at evenly spaced positions in key order: 42 from block A and 18 from block B, over 15 flight dates (2019-03-02 .. 2019-04-29).
  - No 1 km cell appears twice.
- **Build checks:** each tile's decoded count, its 15 points-by-return counts and its XYZ bounds are checked against the header. Each sample must also have at least 64 distinct values and no single value above 50%.
- **Everything is kept:** all points, including class 7 noise and class 45 no-bottom returns.

  | Class | Points |
  |---|---|
  | 1 | 71,524,561 |
  | 45 | 19,823,022 |
  | 41 | 18,718,028 |
  | 7 | 2,370,452 |
  | 2 | 1,877,150 |
  | 40 | 303,094 |

## Accepted output

| Item | Value |
|---|---|
| Primary series | `usvi_topobathy_z_code_i32` (int32 LE, native_numeric) |
| Samples | 60 |
| Primary values | 114,616,307 |
| Primary bytes | 458,465,228 |
| Sample size | 719,513 .. 3,185,626 values (median 2,083,136.5) |
| Download | 736,507,407 tile bytes + 66,200-byte metadata XML |
| Per-tile code range | ±21,041 .. ±38,148 (symmetric about the OCM midpoint offset) |
| Decoded heights | -160.33 .. 668.37 m |
| Distinct codes per tile | 464 .. 16,840 |
| Max dominant-value share | 3.98% |
| Values outside int16 | 1,282,505 (1.12%) in 14 of 60 tiles |
| Byte-lane entropy (lanes 0..3) | 7.97 / 5.29 / 0.109 / 0.109 bits |
| Strict v2 | STRONG: best_bf 5.61 (top op `zl.tokenize_numeric_sorted`), gap -0.2%; nearest `elexon_bmrs_bod_ccgt_offer_price_pence_i32` at fdist 0.540, d_bf 4.74, c_top3 2.77, not a clone |

### Width caveat (accepted)

int32 is the native LAS 1.4 Z storage width, and the recipe does not widen it. Because OCM centres the offset, the bulk of the codes (sea level at about -9,600 to -30,200) need about 15–16 signed bits, and the upper 16 bits are mostly sign extension: 0xFFFF for 98.6% of values and 0x0000 for the rest.

Values still genuinely leave int16 in 14 of 60 tiles, at up to ±38,148, so no lossless narrower standard width exists. Most of the out-of-range values (1.27M) are one tile's class-7 cloud-return layer at about 600 m (`vi_block_A/20190403_324479e_2032500n`, 41% noise). The rest are sparse high and deep noise extremes.

This matches the accepted `cloudnet_cl51_ceilometer_backscatter_codes_i32`, whose native int32 upper half is mostly sign extension with 0.005% of values beyond int16 in 13 of 21 samples. It differs from the screened-out OOI RCA hydrophone i32, whose values all fit int16. In short, the family is an honest but upper-byte-poor 32-bit stream.

### Documentation note

The recipe README and the manifest's semantic_meaning give stale descriptive figures, which the table above corrects:

| Item | README / manifest | Census |
|---|---|---|
| Code range | ±34,308 | ±38,148 |
| Distinct codes per tile | 719..10,176 | 464..16,840 |
| Lowest heights | about -130 m | -160 m |

The scope claims (60 tiles, value and byte totals, all points, no filtering) are exact.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32` passed. Its one hollow-width warning came from a subsampled scan (-31215..33304); the full census above answers it.
- **Verify:** I ran `JOBS=60 bash staging/<id>/verify.sh` myself and it exited 0.
  - All 60 samples were re-derived by `struct.iter_unpack('<8xi18x')`, a different path from build's byte slicing, and are byte-identical.
  - sha256, min/max, z_offset/scale, stray-file, floor, cap and manifest-total checks passed.
- **Build is local-only:** build.sh reads only `.data/downloads` and `tools/laz`.
- **Download:** download.sh is curl-only, resumable and stall-bounded. It validates size, ETag (single-part and multipart), LAS 1.4, PDRF 6, 30-byte records, scale, point count and Z offset.
- **Bytes:** I inspected 9 samples, then ran a full 60-sample census with `array`/`struct`.
  - Index min/max match the stored values, and no two samples share a sha256.
  - Heights are physically sensible: water bulk within ±1 m of 0 m, land tiles 25–135 m, seafloor down to about -100 m, and noise extremes.
  - Median |Δ| is 4–6 codes on water tiles and about 150 on land tiles.
  - The out-of-int16 census was traced to specific tiles and classes.
- **Rights:** I fetched the awslabs registry YAML and read the pinned metadata XML constraint blocks myself.
- **Novelty:** checked with `novelty.py --url/--terms`, `--type laser_range`, `--instrument`, `--archive`, `--vocabulary` and `--list-width 32`. I ran them through a scratch wrapper because another recipe has a malformed URL that crashes `normalize_url`.
  - Project 9413 is used nowhere else.
  - Downstream has only the swisstopo Z and geiger X LAS i32 mirrors at 32 bits.
- **Strict v2 (driver):** STRONG. The redundant, sibling, fill and interleave lists are all empty.
