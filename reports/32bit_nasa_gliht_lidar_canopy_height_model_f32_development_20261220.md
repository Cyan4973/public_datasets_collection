# NASA G-LiHT lidar canopy height model float32: development report

## Outcome

Accepted `nasa_gliht_lidar_canopy_height_model_f32`: native IEEE float32 canopy height in metres on a 1 m UTM grid. One sample is one whole G-LiHT CHM segment GeoTIFF (`<campaign>_l<L>s<S>_CHM.tif`), one producer granule per sample. Line L and segment S are a ~1 km tile of a flight line; long flight lines are tiled further in the 2012 AMIGACarb campaigns.

How it differs from the nearest local families:
- `ctrees_ca2020_naip_tree_height_u8` is the only other canopy-height family. It is 8-bit model output (a NAIP U-Net, heights × 2.5), from a different sensor and process.
- The float32 DEMs `pgc_arcticdem_v41_mosaic_dem_elevation_f32` and `noaa_ocs_bluetopo_4m_bathymetry_elevation_f32` hold absolute elevations, not heights above ground.
- The 32-bit lidar families (3DEP, swisstopo, Ouster, VLS-128) are point records, not grids.

Novelty is `new_source`. Strict v2 measured it **STRONG**:
- Nearest family `worldclim_tavg_10m` at fdist 0.7385 (d_bf 0.051, c_top3 0.39).
- Own depth-3 best_bf 6.36, top op `zl.tokenize_numeric_sorted`.
- Transformer gap +0.42%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** the NASA GSFC G-LiHT public file tree `https://glihtdata.gsfc.nasa.gov/files/G-LiHT/` (1,614 campaign directories on 2026-12-20), anonymous HTTPS.
- **Pinned objects:** 30 `<campaign>/lidar/geotiff/<campaign>_CHM.tar.gz` archives, 442,335,657 bytes, 4,243,671,040 uncompressed.
  - `sources.tsv` pins Content-Length, Apache ETag, Last-Modified and the gzip trailer (CRC32 + ISIZE).
  - `download.sh` HEAD-checks size and ETag, transfers resumably, validates size, the trailer, full decompression and every CHM member's TIFF layout, then records a SHA-256 per archive. Build and verify re-check those hashes.
- **Rights:** full and open NASA Earth Science data, and US Government works produced by GSFC staff.
  - The G-LiHT portal FAQ says the program "promotes the full and open sharing of data with all users, in accordance with NASA's Data and Information Policy".
  - The same product is distributed by NASA LP DAAC as GLCHMT v001 (DOI 10.5067/Community/GLIHT/GLCHMT.001), with matching per-segment granules. LP DAAC policy: "All LP DAAC current data and products acquired through the LP DAAC have no restrictions on reuse, sale, or redistribution."
  - Citation: Cook et al. 2013, Remote Sensing 5:4045.

## Shape and conversion

- **Natural record:** one CHM segment GeoTIFF from a campaign tar.
- **Pinned layout:** classic little-endian TIFF, one band, BitsPerSample 32, SampleFormat 3, Compression 1, no predictor, chunky strips (one row per strip in practice), no GDAL_NODATA. All 483 members in the 30 archives matched; any other layout is fatal.
- **Conversion:** the StripOffsets/StripByteCounts ranges are concatenated unchanged into row-major [rows, cols] LE float32 (rows north to south). NaN (0x7FC00000, outside the swath), exact +0 ground and ~1e-12 floating-point noise are kept bit-exact.
- **Excluded:** DSM, DTM, CHM_mean, CHM_rugosity, slope, aspect, metrics, reflectance and the per-campaign `*_mosaic_CHM.tif`.
- **Campaign selection (`discover.sh`):** five prefix strata (AK, PR, AMIGACarb, FL, ME/MA), visited in golden-ratio order. Keep tars of 1–30 MB, skip re-flights with an identical ISIZE, and keep 6 campaigns per stratum.
- **Segment rule:** drop a segment if it is all NaN, if one value covers ≥ 80% of it, or if it has fewer than 10,000 finite non-zero heights. Keep at most 4 evenly spaced qualifying segments per campaign (indices floor((2j+1)n/8)).
- **Drop counts:** of 483 segments seen, 419 qualified, 46 were dropped for a dominant value ≥ 80% (all but one NaN-dominated line ends), 5 were all-NaN and 13 had too few heights.

## Accepted output

| Measure | Value |
|---|---|
| Series | `gliht_chm_canopy_height_f32` |
| Primary samples | 116 (AK 22, PR 23, MX 24, FL 24, NE 23) |
| Campaigns | 30 |
| Primary values | 157,553,123 |
| NaN values | 94,165,950 (59.8%) |
| Exact +0 values | 25,984,997 (16.5%) |
| Finite non-zero heights | 37,402,176 |
| Primary bytes | 630,212,492 |
| Sample size, values | min 237,276; median 805,538.5; max 11,171,745 |
| Height range | −5.0e-12 m to 66.59 m |
| Distinct heights per sample | 369 to 20,594 |
| Max dominant fraction | 0.797 |

Bytes by stratum: AK 99,159,060; PR 77,931,984; MX 315,391,856 (long 2012 flight lines); FL 69,905,836; NE 67,823,756.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nasa_gliht_lidar_canopy_height_model_f32` passes. The one warning (54% NaN sampled) is answered under "NaN warning" below.
- **verify.sh:** I re-ran `bash verify.sh` and it exited 0. It runs the self-test, re-checks the archive SHA-256s, re-decodes all segments with an independent reader, checks byte equality, recomputes the statistics, re-applies the selection and checks the manifest totals.
- **Logs:** download, build and verify logs are present under `.data/logs/<id>/`.
- **Own decoder:** a separate struct IFD walker reproduced AMIGACarb_G26_Sep2012 l3s3, FL_20170328_TTI_8 l0s15 and PR_17March2017_60 l0s4 byte for byte. Horizontal and vertical neighbour |Δ| are about equal and roughly 3× below a misaligned offset, which confirms the row-major layout.
- **Byte scan of all 116 samples:**
  - 99–100% of finite non-zero values are exactly on the float32 0.01 m lattice. MX, FL, NE and AK 2014/2025 are 100%.
  - Some AK 2018/2022 and PR strips have 0.1–8.3% x.xx5, x.xx333 and x.xx75 values. These are neighbour-averaged hole fills whose share varies by strip within a campaign: the same process, not a separate regime.
  - There is a single NaN pattern and no −0 or infinity.
  - Biome quantiles are plausible (FL wetland median 0.55 m, ME 13.5 m, MX 14.9 m).
- **NaN warning:** NaN forms contiguous out-of-swath margins of each segment's bounding rectangle (1–2 runs per row plus a few interior holes). That is inherent to the producer granules and kept as-is.
- **Duplicates:** GeoTIFF tie points show adjacent segments abut with no overlap. All sample hashes are unique.
- **Width honesty:** float32 is the producer's native type, and the values are non-integer with some off the lattice. This is consistent with the accepted BlueTopo (cm-rounded f32) and ArcticDEM (1/128 m f32) precedents.
- **Rights:** I fetched the G-LiHT portal page and confirmed the FAQ quote verbatim. NASA CMR shows the CHM as LP DAAC GLCHMT v001. The archived LP DAAC policy page states no restrictions on reuse, sale or redistribution. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url https://glihtdata.gsfc.nasa.gov/files/G-LiHT/` with G-LiHT, canopy-height and site terms, plus a bare-host query, found nothing in recipes, registry, ledger or downstream.
  - `--type canopy_height_raster` lists only the 8-bit CTrees model product. The instrument and archive keys have no matches.
- **Notes for the future:**
  - The manifest's license URL (`science.nasa.gov/.../data-information-policy/`) now returns 404. The LP DAAC GLCHMT policy is stronger evidence for the same objects.
  - The manifest says "whole flight-line strip". Each TIFF is more precisely a producer segment granule of a flight line, which is still the natural record.
