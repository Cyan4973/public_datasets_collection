# opentopography_satellite_stereo_erdas_lps_laz_x_i32

Native LAS int32 **X record codes** of **satellite-stereo photogrammetric
point clouds**. The points are dense surface points matched from Airbus
**Pléiades** stereo or bi-stereo imagery with the **Leica Photogrammetry Suite
(LPS) in ERDAS IMAGINE**, exported as LAS, then compressed with LAStools
laszip. They come from six CC BY 4.0 OpenTopography Community DataSpace
datasets of the 2023 series *Point clouds derived from satellite imagery*,
which maps active faults in China, Kyrgyzstan and Azerbaijan. Each sample is
the chunk-aligned leading prefix of one delivered file: 2,000,000 points,
which is 40 LASzip chunks. Each sample is one little-endian int32 array in
stored point order.

There are **two primary series**, one per ERDAS export variant. The header
LAS version separates the two variants, and they have different point-order
regimes (see *Two regimes* below):

| Series | Files | Sites |
|---|---|---|
| `satstereo_erdas_las13_x_code_i32` | 9 | Changma 2015 (changma2-5), Karakudzhur 2018 (kz_east, kz_mid_merge, kz_west), Naryn 2018 (naryn_east, naryn_west) |
| `satstereo_erdas_las12_x_code_i32` | 11 | Salyan 2021 (8 files), Changma 2015 (changma16), Weinan 2013 (78442_points), At-Bashi 2018 (at-bashi_5148) |

## Source

- Bucket: anonymous MinIO `https://opentopography.s3.sdsc.edu/dataspace/`,
  under `<OTDS id>/pointcloud/`. The ETags are placeholders, so there is no
  server-side digest.

| DataSpace id | DOI | Title (DataCite) | Creator | Files used |
|---|---|---|---|---|
| OTDS.082023.32646.1 | 10.5069/G9SJ1HSG | ... Changma, China, 2015 | Walker, R. T. | 5 |
| OTDS.082023.32643.6 | 10.5069/G9J101D1 | ... Karakudzhur, Kyrgyzstan, 2018 | Dianala, J. D. | 3 |
| OTDS.082023.32643.7 | 10.5069/G98G8HXK | ... Naryn, Kyrgyzstan, 2018 | Dianala, J. D. | 2 |
| OTDS.082023.32643.5 | 10.5069/G9NS0S3M | ... At-Bashi, Kyrgyzstan, 2018 | Dianala, J. D. | 1 |
| OTDS.092023.32638.1 | 10.5069/G9H13076 | ... Salyan, Azerbaijian, 2021 | Marshall, N. | 8 |
| OTDS.102023.32649.1 | 10.5069/G93R0R3W | ... Weinan, China, 2013 | Zhou, Y. | 1 |

- License: every DataCite record gives `rightsIdentifier = cc-by-4.0`
  ("Creative Commons Attribution 4.0 International"). `download.sh` fetches
  all six records and checks them.
- Processing, per the DataCite abstracts: Pléiades stereo or bi-stereo
  imagery from Airbus Defence and Space, processed by the Leica
  Photogrammetry Suite built into ERDAS Imagine.
  - **Caveat:** the Salyan abstract instead says "derived via Agisoft
    Metashape". All 8 Salyan LAZ headers say generating_software
    `ERDAS IMAGINE 2020`, and their X statistics match the ERDAS-attributed
    LAS 1.2 files from other sites (changma16, Weinan, At-Bashi). Examples:
    zlib ratio 1.45-1.49 against 1.46-1.48, and median |dX| of
    12-17 k codes in both groups. So the selection keeps them on the header
    rule. It is possible that Salyan was matched in Metashape and written
    through ERDAS. The data do not show a separate regime.

## Selection and scope

The selection was made in two steps.

1. **Bucket-wide scan** (2026-12-24, `discover.sh` documents it). It covered
   293 top-level OTDS prefixes. Every point-cloud file of the 2023-2024
   datasets (290 files) had its header read. The other years got one header
   per dataset, then every file of each dataset with an ERDAS header. A mixed
   pre-2023 dataset whose first file is not ERDAS would therefore be missed.
   ERDAS-generated point clouds turned up in 15 datasets.
2. **Header rule**, content-blind (`scripts/resolve_sources.py`). A file must
   have:
   - generating_software starting with `ERDAS IMAGINE`;
   - X and Y scale exactly **0.001**;
   - PDRF 0 or 2, LAS 1.2 or 1.3;
   - LASzip compressor 2 with fixed 50,000-point chunks;
   - at least 2 M points;
   - a home in one of the CC BY 4.0 satellite-series datasets.

   21 files pass the ERDAS + 0.001 m part. Two of them are excluded
   (`excluded.tsv`):
   - `urji.laz` (OTDS.022019.32637.4, ERDAS IMAGINE 2015, Ethiopia): its
     DataCite record 10.5069/G9W0941H has rights "Not Provided".
   - `uzbek_merged.las` (Ugam-Chatkal, uncompressed LAS 1.3): the screener
     asked for a check, and a 200,000-point probe showed **all** X steps are
     >= 0. The file is sorted by X, a merge product rather than the native
     export order (zlib ratio 3.0). As a guard, `build_x.py` and
     `verify_x.py` also reject any prefix whose share of non-decreasing X or Y
     steps is above 0.99.
   - Everything else in `excluded.tsv` fails on header facts: Metashape
     drone files, and ERDAS files at 1e-5, 1e-4 or 0.01 m XY scale. These are
     different tick lattices, so they would be different families.

That leaves **20 files**, all PDRF 2 except at-bashi_5148, which is PDRF 0.
X is the first int32 of the record in both formats.

**Prefix bound.** Whole files hold 42-283 M points (0.28-1.9 GB each). Each
sample is the first 40 chunks, following the Eaton recipe's precedent. The
boundary is exact:

1. The int64 chunk-table pointer at `offset_to_point_data` gives the table
   position.
2. A small range GET fetches the table.
3. The decoded table gives each chunk's compressed length, so the prefix
   range ends exactly after chunk 40 (8.9-14.1 MB per file).

`kz_east_utm.laz` has a LAStools LASindex (`.lax`) EVLR, 58,816 bytes,
appended after its chunk table. It is detected and not fetched, since the
tail range covers the table only.

The download is 228,450,948 bytes (20 prefixes + 20 tables) plus the six
DataCite JSONs. The primary output is 20 × 8,000,000 B = 160 MB (40 M values).
Each prefix covers the first 0.7-4.7 % of a file's points, the leading rows
of its matching grid. Like the Eaton recipe, this is a bounded subset and not
whole files.

## Two regimes (why two series)

The 200,000-point probes of all 20 files sort cleanly by **header LAS
version**, and the split does not follow site. changma16 and changma2-5 come
from the same site, imagery and software (ERDAS IMAGINE 2020), yet fall on
opposite sides:

| | LAS 1.3 export (9) | LAS 1.2 export (11) |
|---|---|---|
| VLRs | 3 (GeoTIFF keys, ASCII, laszip) | 4 (adds LASF_Spec record 4) |
| intensity | 0 | 257 / 771 |
| point walk | along image columns: Y steps ~0.5-1 m, X nearly constant | interleaved grid positions, large repeated X jumps |
| median \|dX\| (codes) | 121-2,451 | 12,237-17,362 |
| most frequent dX | ±5..±34 | e.g. +9,347, +12,894, +13,235, +15,090, -3,964 |
| zlib ratio of X | 1.74-2.11 | 1.45-1.49 |

Pooling them would mix two compression regimes. So following the
one-series-per-regime rule, each variant is its own homogeneous series. Within
each series all files share the 0.001 m lattice, the PDRF-2 layout (except
the PDRF-0 at-bashi file, with the same X field) and the ERDAS export order.

## Format and conversion

`build.sh` decodes each prefix with the repository decoder
`tools/laz/laszip.py`, imported and not copied. It works chunk by chunk with
`decode_pointwise_chunk`, and it requires two things of every chunk: it
consumes exactly its chunk-table byte length, and it yields 50,000 points.

Bytes 0..3 (X) of each record are written unchanged as little-endian int32 to
`samples/<id>/<series>/<file stem>.bin`. No scale, offset, sort or filtering
is applied. Easting in metres is code × 0.001 + `x_offset`, and
`samples.jsonl` records `x_offset`, `x_scale`, the source DOI and the LAS
version. Each header X offset is the centre of the file's X extent, so codes
are signed and reach about ±1.1e7.

## Checks

- `download.sh` requires HTTP 206 for every range and refuses a 200 answer
  (full file). It checks:
  - prefix length, and SHA-256 of the header block
    `[0, offset_to_point_data + 8)`;
  - table length and SHA-256;
  - the layout constants and the pinned LAS version, PDRF, point count,
    X offset/bounds and table pointer;
  - the decoded chunk table: its 40 leading sizes and its exact span.

  It records the whole-prefix SHA-256 in `download_plan.tsv` and moves an
  invalid payload aside.
- `build.sh` checks:
  - the layout and the pinned facts;
  - the exact consumption of every chunk;
  - that decoded X/Y/Z lie inside the header bounds;
  - the sort guard;
  - that there are at least 64 distinct codes and no code above 50 %.

  It writes `filtered/<id>/ingest_stats.json` with per-file order
  diagnostics (X/Y monotone shares, |dX| median and p90, top dX), code and
  easting ranges and distinct counts.
- `verify.sh` takes an independent path. It rebuilds each file as a sparse
  file (prefix at 0, chunk table at `table_offset`, true apparent size). It
  then decodes that file with `laszip.read_header`, `read_chunk_table` and
  `iter_chunks(max_points=2,000,000)`, and re-extracts X with `struct`. It
  then checks:
  - the header facts (ERDAS, 0.001 scale);
  - every sample, byte-compared against the re-derived codes;
  - that every `code*0.001 + x_offset` lies in the header X range;
  - the sort guard;
  - index sha256/min/max on the stored int32;
  - stray files, floors, the 1 GB cap, and per-series manifest totals.
- Author self-test on scratch data (4-chunk probe prefixes, constants patched
  in a scratch copy):
  - check_payload, build and verify all passed for the 20 files;
  - verify caught one flipped byte in a sample;
  - check_payload caught one flipped byte in a header block.

## Novelty and nearest families

- This is the first **spaceborne optical stereo** point cloud in the local
  corpus at any width. The 32-bit LAS coordinate families are:
  - crewed Geiger-mode ALS X (`usgs_3dep_nc_geiger_laz_x_i32`);
  - crewed ALS / topobathy / TLS Z;
  - sUAS Metashape SfM X (`opentopography_ca21_bunds_sfm_metashape_laz_x_i32`);
  - UAV lidar X (`opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32`).

  This recipe differs in platform (0.5 m-class pushbroom satellite stereo with
  RFM orientation) and in software (ERDAS LPS dense matching with an
  image-grid export order).
- **Author pre-gate.** Strict v2 `zlsim.py gate` was run in scratch on the
  200,000-point probes of all 20 files (two series, 9 and 11 files):

  | Series (probe) | verdict | nearest | fdist | own best_bf | gap |
  |---|---|---|---|---|---|
  | LAS 1.3 | OK | OOI OptaSense DAS phase i32 | 0.251 | 2.54 | +0.13 % |
  | LAS 1.2 | OK | tr_train open_buildings_geometry_f32 | 0.302 | 2.44 | −4.68 % |

  Other neighbours:
  - Eaton UAV X: fdist 0.46 / 0.31, d_bf ≥ 0.35.
  - OSM dense-node e7 lat/lon: fdist 0.45-0.54.
  - Neither NC Geiger X nor CA21 SfM X is among the 8 nearest of either series.

  No redundant series and no sibling clones were found, so the LAS 1.3 and
  LAS 1.2 series are not clones of each other. The verdict must be
  re-measured on the full 2 M-point build.
- Y and Z of the same points are not emitted. Y is a statistically symmetric
  sibling axis, and Z varies by terrain. No other widths or fields are taken
  from these files.

## Caveats

- 8 of the 20 samples (8 of 11 in the LAS 1.2 series) come from one Salyan
  dataset (one site, 2021). Their X ranges are distinct, but
  `5788510_11c_1_1/1_2` and `5790887_88f_1_1/1_2` look like halves of the
  same scenes.
- The source offers no more same-scale ERDAS files. 9 and 11 samples per
  series sit between the minimum and acceptable guidance.
- Each sample is a leading prefix (0.7-4.7 % of the file), not a whole file.
