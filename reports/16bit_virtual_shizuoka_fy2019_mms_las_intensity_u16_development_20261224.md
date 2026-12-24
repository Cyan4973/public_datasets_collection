# Virtual Shizuoka FY2019 MMS LAS intensity uint16 development

## Outcome

Accepted `virtual_shizuoka_fy2019_mms_las_intensity_u16`. It is the per-point return intensity of a survey-grade, vehicle-mounted mobile mapping system (MMS) lidar, taken from the Virtual Shizuoka FY2019 "Ground" point cloud (Southeast Mt. Fuji and Eastern Izu Peninsula, Shizuoka Prefecture, Japan).

All other accepted 16-bit LAS intensity families are airborne: `dc_lidar_2015_intensity_u16`, `ign_lidarhd_terrainmapper_intensity_u16`, `noaa_ngs_potomac_topobathy_vq880g_intensity_u16` and `arpa_i_insights_geiger_lidar_point_intensity_u16`. Vehicle-mounted lidar intensity exists locally only at 8-bit (`boreas_velodyne_alpha_prime_intensity_u8`, `zenodo_livox_mid360_driving_reflectivity_u8`). Novelty kind: `new_source`.

## Source and rights

- Source: AWS Open Data bucket `s3://virtual-shizuoka` (ap-northeast-1), managed by AIGID, under keys `2019/MMS/Ground/08/<grid50000>/<nn>/<grid500>.zip`. Access is anonymous HTTPS.
- Pinning: 30 zips with sizes, S3 multipart ETags (16 MiB parts), member CRC-32 and size, LAS header point counts and SHA-256, all enforced by `download.sh`. Total download: 2,304,955,810 bytes.
- License: the AIGID README states "The datasets of Virtual Shizuoka is distributed a dual license: CC-BY 4.0 and ODbL." Its Data section covers airborne, bathymetric and mobile mapping system point clouds in this bucket. The AWS registry `virtual_shizuoka.yaml` gives the same license for `arn:aws:s3:::virtual-shizuoka` and does not mark the bucket requester-pays.
- The recipe uses the CC BY 4.0 option, and the README and manifest credit AIGID / Virtual Shizuoka.

## Shape and conversion

- **Natural record:** one National Basic Map Grid level-500 tile, i.e. one zip holding one deflated `<tile>.las`. It is LAS 1.2, point data record format 3, 34-byte records, scale 0.001, EPSG:6676.
- **Selection:**
  - 2019/MMS holds 1,795 zips (1.56 TB, median 746 MB). The recipe takes the 52 zips of 40–110 MB, sorted by key, and keeps 30 evenly spaced ones (indices `round(i*51/29)`).
  - Sheet breakdown: ME 1, MF 1, NE 8, NF 8, OE 3, OF 9.
  - Generating software: 27 tiles "TerraScan", 3 "LAS Tool" (system identifier "Aero Asahi Corp.").
  - Tiles in this band are mostly sheets crossed by only part of a road. Each tile is taken whole.
- **Field:** LAS `Intensity`, a uint16 little-endian at record offset 12. It is copied unchanged in stored point order, with every class and return kept.
- **Quantization:** values follow the producer's LAS normalization of a roughly 12-bit sensor code to 16 bits, `round(code × 65535/4000)`, so adjacent levels are 16 or 17 apart. 65535 is the saturation (code 4000) value. Zeros are native weak returns. Both are kept and counted per tile in the index.
- **Point order:** each tile holds two contiguous scanner-head blocks (`user_data` 1, then 2), each nearly GPS-time ascending.
- **Excluded:** RGB (8-bit shifted left by 8, so the low byte is hollow), XYZ, GPS time, classification, point source ID, FY2020/FY2021 MMS (FY2021 is a ×255 8-bit sensor with 36-byte records), and the LP/ALB/Grid products.
- **Regime guards (build and verify):** at least 500 distinct values, max at least 10,000, ×255/×256 lattice share of nonzero values at most 0.5, zero share at most 0.6, top nonzero level at most 5%. verify additionally rejects any sample whose mode share is 0.8 or more, and duplicate samples.

## Accepted output

- Series: `mms_intensity_u16` (primary, native_numeric, uint16 little-endian)
- Primary samples: 30
- Primary values: 156,531,946
- Primary bytes: 313,063,892
- Minimum sample: 2,413,933 values (08NF4293)
- Median sample: 4,953,549.5 values
- Maximum sample: 7,411,745 values (08NF9334)
- Distinct levels per tile: 1,961–3,761. Max is 65535 in 22 tiles, otherwise 33,111–63,929.
- Zero share per tile: 0.017%–8.2%. Saturation count (65535) per tile: 0–5,611.
- Per-tile medians: 14.9k–22.0k (17.6k–22.0k in 29 of 30 tiles). Per-tile 95th percentiles: 22.6k–26.8k.
- Strict v2 (driver): OK. Nearest is local `noaa_ngs_potomac_topobathy_vq880g_intensity_u16` with fdist 0.249, d_bf 0.042, c_top3 0.135, gap 0.01%, not a clone. best_bf is 1.89 and the top op is `zl.tokenize_numeric_sorted`. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it exited 0, with an independent raw-zlib and `struct.iter_unpack` path, a byte comparison of all 30 samples and a recompute of the index.
- **Checksums:** `sha256sum -c` of all 30 local zips against the SHA-256 pinned in `sources.tsv` returned all OK.
- **Build is local-only:** `build.sh` reads only local zips and has no network code. No credentials appear in any script.
- **Independent decode:** with zipfile and a full PDRF 3 record `struct` parse of 08ME8858 (LAS Tool) and 08NF4293 (TerraScan), the samples match every point.
  - I also read the headers (LAS 1.2, PDRF 3, 34-byte records, header point counts and return counts consistent) and the other point fields.
  - Point source IDs are per-pass run IDs, and the scan angle is always 0.
- **Lattice and heads:** analysis of 4 tiles confirms the ×65535/4000 lattice is identical across both processing chains and both scanner heads. Head blocks are contiguous (exactly 2 runs per tile), not interleaved, and have similar medians.
- **Sample files:** distribution summary of all 30 files read directly: tiles are consistent, there are no blocky zero runs (longest 303), and there are no degenerate samples.
- **License:** I fetched the AIGID README and the AWS registry YAML with curl and confirmed the dual license covers the MMS data objects in the bucket.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` show no prior Virtual Shizuoka or MMS 16-bit family. The rejected `aigid_yamagata_mms_lidar_intensity_u8` is a different archive at 8-bit, and its retry note points to this kind of candidate. `novelty.py --url` crashes on an unrelated corpus URL ("Invalid IPv6 URL"), so URL matching was not run by tool.
- **Minor documentation notes (not blocking):**
  - The builder summary's "zeros 0.02–1.9%" understates 08MF8058 (8.2%). The README and manifest wording "0–20%" covers it.
  - The README's novelty paragraph quotes a preliminary prefix-based nearest neighbour (`aswf_openexr_rgb_half_f16_interleaved`). The full-output nearest neighbour is the Potomac intensity family above.
  - The ×65535/4000 lattice is not spelled out in the README.
