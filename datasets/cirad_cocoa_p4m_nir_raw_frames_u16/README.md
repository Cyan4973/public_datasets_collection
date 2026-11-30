# CIRAD cocoa agroforestry drone survey: DJI P4 Multispectral raw NIR frames (uint16, 10 significant bits MSB-aligned)

Status: staging (built and verified on the real archives).

## Source

- CIRAD Dataverse, *Dataset of RGB and multispectral aerial images of cocoa
  agroforestry plots (Divo, Côte d'Ivoire)*, doi:10.18167/DVN1/MK2ZRG,
  V1.1, released 2025-04-08.
  Authors: Lammoglia, Danumah, Akpa, Assoua Brou, Kassi (Cocoa4Future).
- License: **CC BY 4.0**. Evidence: the Dataverse API `latestVersion.license`
  reads `{name: 'CC BY 4.0', uri: 'http://creativecommons.org/licenses/by/4.0'}`.
  All files are unrestricted, with no terms of access. `download.sh`
  re-checks this on every run.
- Description (upstream): raw multispectral and RGB images of ten cocoa
  agroforestry plots, captured in May 2022 at 80 m altitude with 70 % side and
  80 % front overlap, GSD < 5 cm, using a DJI Phantom 4 with one RGB camera
  and five spectral cameras (B, G, R, RedEdge, NIR).

## What is collected

Each NIR capture from two plots, `plot_B03` (datafile 24397, 671,944,778 B,
MD5 `82fe490a…`) and `plot_B10` (datafile 24417, 707,913,048 B, MD5
`ca232ad4…`). These are the two smallest archives of the ten. Both come from
the same campaign (May 2022), drone, camera and mission altitude. One sample
is one NIR frame: 1300 x 1600 uint16, row-major, little-endian, 4,160,000
bytes. Values are exactly as stored.

Why two plots: one plot is expected to give only about 45-55 NIR captures.
The second plot doubles the scene diversity (a different canopy) for the same
regime and only about 0.7 GB of extra download. Taking all ten plots would
need about 17 GB of download and about 4.8 GB of output, above the 1 GB cap.

- Band selection uses the XMP metadata, not the filename.
  `drone-dji:BandName` and `Camera:BandName` must agree and equal `NIR`, and
  `SensorIndex` must be 5. Probe of B03: `DJI_0011..0015.TIF` are Blue,
  Green, Red, RedEdge, NIR. Any frame where the filename suffix disagrees
  with the XMP band is counted in `ingest_stats.json`.
- The Blue, Green, Red and RedEdge TIFFs and the RGB images are left out.
  No per-band sibling family should be proposed from this source.

## Encoding facts (from the probe; re-checked at build)

- TIFF layout: baseline `II*`, 1600x1300, BitsPerSample 16, Compression 1,
  Photometric 1, SamplesPerPixel 1, RowsPerStrip 1300. There is a single
  4,160,000-byte strip at offset 8, followed by the IFD and the DJI XMP
  (tag 700).
- The stored values carry **10 significant bits, MSB-aligned**: value =
  code << 6 with code 0..1023, so every value is a multiple of 64. Over all
  212,160,000 collected values the bitwise OR is `0xFFC0`. DJI describes the
  P4M band sensors as 12-bit, but the stored TIFF values carry only 10
  significant bits. Realized codes are 68..959 (values 4352..61376), with
  767-845 distinct values per frame.
- Any value that is not a multiple of 64 is fatal in both `build.sh`
  (`v & 63`) and `verify.sh` (`v & 0x3F`). The data is **not** right-shifted;
  the stored form is the native representation.
- Black level: TIFF tag 50714 BlackLevel = 4096 (= code 64) and XMP
  `Camera:BlackCurrent` = 4096. It is not subtracted.
- Probe frame `plot_B03/Image multi/DJI_0015.TIF` (NIR): min 6144, max
  60928, mean 27184, 826 distinct values, exposure 961 µs, gain 1.0,
  relative altitude 80.0 m. The Blue frame `DJI_0011` reaches 65344 on 95
  pixels. Saturation statistics for the collected frames (count of pixels
  >= 65280 per frame) go in the index and in `ingest_stats.json`.

## Filtering and degeneracy

- Fatal: a malformed layout, XMP band names that disagree, an NIR frame with
  SensorIndex != 5, a duplicate capture UUID, or any value that is not a
  multiple of 64 (not 10-bit MSB-aligned).
- Skipped and listed in `ingest_stats.json`: constant frames, frames where
  one value covers more than 50 % of pixels, and frames where more than 10 %
  of pixels are >= 65280 = 1020 << 6, the top 4 of the 1024 codes
  (saturated). Takeoff and landing frames are not
  removed by altitude. The relative-altitude range of the collected frames
  is reported, and frames are skipped only if they are degenerate under the
  rules above.

## Realized scope

- **102 frames**, 424,320,000 bytes (102 x 4,160,000), 212,160,000 values.
  Every value is a multiple of 64 (10 significant bits MSB-aligned; OR of all
  values = `0xFFC0`). Realized codes 68..959 (4352..61376); black level 4096
  = code 64; 767-845 distinct values per frame.
  - `plot_B03`: 50 NIR frames (out of 50 captures x 5 bands; 50 RGB JPEGs
    under `Image RGB/` left out). Flown 2022-05-05 14:38:46 to 14:46:17.
    Exposure 870 to 1141 µs. Frame mins 4352 to 7744, maxes 57024 to 61376,
    means 19,399 to 28,172, 771 to 845 distinct values per frame.
  - `plot_B10`: 52 NIR frames (out of 52 captures x 5 bands; 52 JPEGs under
    `Image optique/` left out). Flown 2022-05-05 14:07:57 to 14:14:32.
    Exposure 1119 to 1367 µs. Frame mins 5056 to 7104, maxes 56384 to 60608,
    means 23,518 to 28,577, 767 to 838 distinct values per frame.
- Band check: every `Image multi` TIFF carried consistent XMP band names.
  The XMP band always matched the filename suffix (0 mismatches). Each plot
  has the same count for all five bands.
- Skipped: **none**. No frame was constant or dominated by one value (the
  largest single-value fraction is 0.61 %). No frame has any pixel >= 65280
  (global max 61376), so the NIR band shows **no saturation**. No pixel is
  below the black level of 4096 (global min 4352).
- Relative altitude 79.8 to 80.9 m for every frame. The archives contain no
  takeoff or landing frames, so nothing was removed for that reason. One
  drone ID, sensor gain 1.0 throughout, black level 4096 throughout.

## Scripts

- `download.sh`: fetches the Dataverse metadata JSON and checks the license,
  release state, and pinned sizes and MD5s. It then downloads both archives
  with resumable curl (stall-based abort), verifies the MD5s, and checks that
  the first file member of each archive is a valid P4M band TIFF.
- `build.sh`: streams each archive with `tarfile` and emits NIR frames. It
  writes `index/<id>/samples.jsonl` (with per-frame XMP provenance and
  statistics) and `filtered/<id>/ingest_stats.json` (band counts, other
  members, skips, ranges).
- `verify.sh`: re-derives everything with an independent zlib tar walker and
  TIFF reader (`scripts/verify_lib.py`). It compares sample bytes, sha256,
  index fields, the skip list and the manifest scope.
- `scripts/selftest.py`: synthetic archive test of both parse paths
  (`python3 -I scripts/selftest.py scripts /tmp/<scratch>`).

## Novelty and risks

- Novelty: a **new source and instrument in a known modality**, not a new
  modality. It is the first DJI P4 Multispectral (UAV multispectral band
  camera) family. The nearest accepted relatives are
  `zenodo_flir_vue_iceberg_thermal_u16` (16-bit drone thermal camera frames),
  `sentinel2_l2a_reflectance_cogs_u16` (orbital multispectral rasters, incl.
  NIR) and `tumvi_euroc_1024_cam_frames_u16` (terrestrial camera frames).
  TUM VI stores 12-bit codes in steps of 16; this source stores 10 significant
  bits in steps of 64, so the conventions differ.
- Breadth (measured by the driver): `zlsim` verdict STRONG; the nearest
  family is `downstream:hyg_star_apparent_mag_mmag_i16` at distance 0.1293.
- Scope: 102 frames from two plots flown with 70/80 % overlap, so
  neighbouring frames share scene content.
