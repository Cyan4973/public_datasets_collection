# opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32

Native LAS int32 **X record codes** of small-UAV lidar points (DJI Matrice 350
RTK carrying a **DJI Zenmuse L2**, processed in DJI Terra with PPK). The
source is the OpenTopography Community DataSpace dataset *UAV LiDAR Surveys
for Quantifying Post-Eaton Fire Sediment Mobilization, CA* (OTDS.092026.6340.1,
doi:10.5069/G9M043MB, CC BY 4.0, Haireti, Chen, Geyman and Lamb 2026, Caltech
GPS). It covers 20 debris basins along the San Gabriel Mountains front,
surveyed on 7 dates from 2025-10-31 to 2026-02-27. Each sample is the
chunk-aligned leading prefix of one survey (500,000 points = 10 LASzip
chunks): one little-endian int32 array per basin-date survey, in stored
point order.

## Source

- Bucket: anonymous MinIO `https://opentopography.s3.sdsc.edu/dataspace/`,
  prefix `OTDS.092026.6340.1/`. The listing (2026-12-24, one page, not
  truncated) has 465 keys. 116 of them are `.laz` files (41.65 GB) under
  `pointcloud/<event>/<Before|After>/`. The rest are rasters and
  `docs/PostFireSediment_Haireti_metadata.pdf`. The ETags are all-zero
  placeholders, so there is no server-side digest.
- **Deduplication:** a survey date is both one storm event's "After" and the
  next event's "Before". The same file then appears under both folders,
  byte-identical with an equal size. Surveys are keyed on the basename
  `<yyyymmdd>_<Basin>.laz`. 116 keys collapse to **97 unique surveys**, and
  `scripts/resolve_sources.py` uses the lexicographically first key of each.
- Metadata PDF:
  - acquisition: 100-120 m AGL with terrain following, 80 % front / 20 %
    lateral overlap, 6 m/s, RGB collection, about 500-700 pts/m²
    (350 pts/m² campaign mean in its Table 4);
  - processing: DJI Terra PPK with a 1 s Emlid Reach RS3 base, clipped to
    each basin;
  - CRS: NAD83(2011) / UTM 11N (EPSG:6340) with NAVD88 heights (EPSG:5703).
  - **Scan mode** (Zenmuse L2 repetitive vs non-repetitive): **not stated** in
    the PDF or on the landing page. The data show multi-return points
    (return numbers 1-5) and scan angles up to ±35°.
- License: the DataCite record gives `rightsIdentifier = cc-by-4.0`
  ("Creative Commons Attribution 4.0 International"). The DataSpace landing
  page has schema.org `license: CC-BY-4.0`. `download.sh` fetches the
  DataCite record and checks it.

## Selection and scope

The selection is header-based and content-blind (`discover.sh` →
`sources.tsv`, `excluded.tsv`). It keeps every unique survey with the common
layout:

- LAS 1.3, compressed PDRF 3, 34-byte records;
- scale 0.0001 m on all axes;
- LASzip compressor 2 (point-wise chunked) with 50,000-point chunks;
- items POINT10 v2 + GPSTIME11 v2 + RGB12 v2.

That gives **89** surveys. Two delivery paths pass: 71 files from
WhiteboxTools 'EXTRACTION' clips and 18 from 'LASzip DLL 3.4'.

The 8 LAS 1.2 files (`excluded.tsv`, all 'LASzip DLL 3.4', mostly
2026-02-13/27 Kinneloa and Sierra Madre) are a different DJI Terra export
variant. Their first 10 chunks take 9.0-9.6 B/point compressed, against 12.9-16.2 for
every LAS 1.3 file. Probe decodes of two of them show:

- only return number 1;
- GPS time with no back-steps;
- user data equal to the scan angle;
- X offsets that are often about 7 km away, so codes reach about 7.4e7.

They are left out.

**Point-order rule (build time, deterministic guard):** `build_x.py`
excludes any survey whose 500,000-point prefix contains no point with return
number > 1, the return-major signature of the LAS 1.2 variant. Excluded
surveys are listed in `ingest_stats.json`, and `verify_x.py` re-applies the
rule independently. The rule was added because the first 100k points of
20260213_KinneloaWest were all first returns. In the full build it **excluded
no survey**: that survey has returns 2-4 later in its 500k prefix (23,517 /
1,004 / 8 points) and GPS back-steps (882 over 1 s), the same interleaved
pattern as the rest. Every one of the 89 kept surveys has a maximum return
number of 2-5.

Delivery groups (`generating_software` in `sources.tsv`) were checked as the
screener asked. The 71 WhiteboxTools 'EXTRACTION' clips and the 18 'LASzip
DLL 3.4' files have the same order statistics: median share of
non-decreasing GPS steps 0.503 and 0.514, median prefix GPS span 7.2 s and
8.5 s, and returns interleaved in all files. So neither group is spatially
re-sorted, and both are kept. One field differs by group without affecting
X: all 18 DLL files carry user data = scan angle, against 2 of 71 Whitebox
clips.

**Prefix bound:** whole surveys hold 5.5-66 M points (85 MB - 1.1 GB each,
about 34 GB for the unique set). Following the bounded first-N-points
precedent of the MOSAiC TLS recipe, each sample is the first 10 chunks. The
boundary is exact:

1. The int64 chunk-table pointer at `offset_to_point_data` gives the table
   position, and a small range GET fetches the table from the file tail.
2. The decoded table gives each chunk's compressed length.
3. The prefix range ends exactly after chunk 10 (6.0-8.1 MB per survey).

Every one of the 97 chunk tables was decoded during discovery. Each spans
exactly `offset_to_point_data + 8 .. table_offset` and has
ceil(points / 50,000) entries.

The download is 659,737,268 bytes (89 prefixes + 89 tails) plus the DataCite
JSON. The primary output is 89 × 2,000,000 B = 178 MB (44.5 M values).

## Format and conversion

`build.sh` decodes each prefix with the repository decoder
`tools/laz/laszip.py`, imported and not copied. It works chunk by chunk with
`decode_pointwise_chunk`, and it requires two things of every chunk: it
consumes exactly its chunk-table byte length, and it yields 50,000 points.

Bytes 0..3 (X) of each 34-byte record are written unchanged as little-endian
int32 to `samples/<id>/eaton_uav_lidar_x_code_i32/<yyyymmdd>_<Basin>.bin`.
No scale, offset, sort or filtering is applied. Easting in metres is
code × 0.0001 + the survey's `x_offset` (EPSG:6340), and `samples.jsonl`
records `x_offset` and `x_scale`.

The X offsets are per file. Some are shared by all basins of one flight,
like 402612.375 for the 2025-10-31 Auburn, Bailey, Carter, Nathaniel Ct and
Sierra Meadow clips, which do not overlap in X. Codes are roughly ±1e7 at
0.1 mm steps and often negative (for example −2.3e6..−0.96e6 for
20251126_SierraMeadow), so the upper int32 bytes and the sign carry
information.

**Point order:** DJI Terra's export order. In the full build, the 500k-point
prefixes span 3.8-27 s of GPS time for 82 surveys, and 59-598 s for 7 clips
(Auburn 2025-10-31/11-26, SierraMeadow 2025-10-31/11-26 and 2026-02-13/27,
LasFlores 2026-02-27) that cross several flight lines. So the order follows
acquisition at the coarse scale and is not spatially re-sorted. Locally it
interleaves returns and nearby time windows: the share of non-decreasing GPS
steps is 0.50-0.84 (median about 0.50). In the probes, successive |ΔX| had a
median of 2.6-3.9 m and a 90th percentile of 8.6-62 m (codes, not metres,
are stored: 1 m = 10,000 codes).

## Checks

- `download.sh` requires HTTP 206 for every range and refuses a 200 answer
  (full file). It checks:
  - prefix length, and SHA-256 of the header block
    `[0, offset_to_point_data + 8)`;
  - tail length and SHA-256;
  - the layout constants, plus the pinned point count, X offset, X bounds
    and chunk-table pointer;
  - the decoded chunk table: its 10 leading sizes and its span.

  It records the whole-prefix SHA-256 in `download_plan.tsv` and moves an
  invalid payload aside.
- `build.sh` checks the layout, the pinned facts, the exact consumption of
  every chunk, and that decoded X/Y/Z lie inside the header bounds with half
  a step of slack. It applies the point-order rule and rejects < 64 distinct
  codes or one code > 50 %. It writes `filtered/<id>/ingest_stats.json`
  with per-survey GPS-order diagnostics, return counts, code and easting
  ranges, distinct counts and run lengths.
- `verify.sh` takes an independent path. In a temp directory it rebuilds
  each original file as a sparse file: prefix at 0, chunk table at
  `table_offset`, apparent size = the source size. It then decodes that file
  with `laszip.read_header`, `laszip.read_chunk_table` and
  `laszip.iter_chunks(max_points=500000)`, which checks each chunk's
  consumed length, and re-extracts X with `struct.iter_unpack('<i30x')`.
  It then checks:
  - the point-order rule, re-applied;
  - every sample, byte-compared against the re-derived codes;
  - that every `code*0.0001 + x_offset` lies in the header X min/max
    (field identity);
  - index sha256/min/max, computed on the stored int32;
  - stray files, floors, the 1 GB cap, and the manifest `sample_count` /
    `total_size_bytes`.

## Realized scope

Build and verify of 2026-12-24 (download 659,814,738 bytes on disk):

- 89 samples, 0 excluded, 44,500,000 int32 values, 178,000,000 bytes; each
  sample is exactly 500,000 values (2,000,000 B).
- 21 basin names over 8 calendar dates (2025-10-31 to 2026-02-27; the
  January event was flown on 2026-01-07 and 2026-01-08); one sample per
  unique basin-date survey.
- Per sample: 135k-447k distinct codes (median 344k), largest single code
  share at most 9.6e-5, mean run length 1.0. Code ranges reach
  -9.0e6..+8.7e6. 30 samples are entirely negative and 14 more cross zero.
- `verify.sh` re-derived all 89 samples through the independent sparse-file
  path; all byte-equal, all inside the header X bounds.
- `tools/autocollect/gate.py`: PASS.

## Novelty and nearest families

- This is the first small-UAV lidar point cloud (DJI Zenmuse L2) at any
  width in the local corpus. The 32-bit LAS coordinate families are crewed
  Geiger-mode ALS X (`usgs_3dep_nc_geiger_laz_x_i32`), crewed ALS Z
  (`swisstopo_swisssurface3d_alps_las_z_i32`), crewed topobathy ALS Z
  (`noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32`), terrestrial Riegl TLS Z
  (`arcticdata_mosaic_riegl_vz1000_tls_z_i32`) and sUAS photogrammetric SfM X
  (`opentopography_ca21_bunds_sfm_metashape_laz_x_i32`, a different
  OpenTopography dataset).
- Author pre-gate: Strict v2 `zlsim.py gate` was run on 8 probe prefixes of
  100,000 points each (2 chunks from 8 LAS 1.3 surveys, 3.2 MB), in scratch
  outside the recipe. Verdict **OK**, no clone:

  | Neighbour | fdist | d_bf |
  |---|---|---|
  | `tess_pdcsap_flux_f32` | 0.264 | 0.040 |
  | IGETS gravimeter counts i32 | 0.278 | |
  | DVSA odometer u32 | 0.293 | |

  Own ratio 1.72 (top op `zl.field_lz`), production gap −6.25 %.
- Full-build gate (`strict_v2.py gate` on the 89 built samples): verdict
  **OK**, no redundant series, no sibling clones, no fill or interleave
  warnings. Own best_bf 1.678 (top op `zl.range_pack`), production geomean
  1.539, gap −5.98 %. Nearest neighbours:

  | Neighbour | pool | fdist | d_bf | c_top3 |
  |---|---|---|---|---|
  | DVSA odometer mileage u32 | local | 0.302 | 0.046 | 0.140 |
  | IGETS gravimeter LGZ counts i32 | local | 0.302 | 0.094 | 0.189 |
  | `h1_md0_d` | nd | 0.305 | | |
  | `prob_dino_attn` | tr_train | 0.316 | 0.035 | 0.048 |
  | `tess_pdcsap_flux_f32` | local / tr_ood | 0.322 | 0.064 | 0.158 |

  Neither the Geiger LAS X families (tr_ood `nc_geiger` or local
  `usgs_3dep_nc_geiger_laz_x_i32`) nor the CA21 SfM X are among the 10
  nearest (the 10th is at fdist 0.363), so both are at fdist > 0.363. All 10
  listed neighbours fail the fdist < 0.15 clone condition by a wide margin.
- Y and Z of the same points are symmetric sibling axes and are deliberately
  not emitted.
