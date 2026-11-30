# CIRAD cocoa agroforestry DJI P4 Multispectral NIR raw frames uint16 development

## Outcome

Accepted `cirad_cocoa_p4m_nir_raw_frames_u16` from CIRAD Dataverse
doi:10.18167/DVN1/MK2ZRG (V1.1, released 2025-04-08).

This is the corpus's first UAV multispectral band-camera family. It is a new
source and instrument in a known camera/raster modality, not a new modality.
The nearest local relatives are `zenodo_flir_vue_iceberg_thermal_u16` (drone
thermal radiometric counts), `sentinel2_l2a_reflectance_cogs_u16` (orbital
multispectral reflectance) and `tumvi_euroc_1024_cam_frames_u16` (12-bit
terrestrial camera frames in steps of 16). The driver measured breadth as
STRONG: the nearest family is `downstream:hyg_star_apparent_mag_mmag_i16` at
distance 0.1293.

## Source and rights

- Source: CIRAD Dataverse, *Dataset of RGB and multispectral aerial images of
  cocoa agroforestry plots (Divo, Côte d'Ivoire)*. Authors: Lammoglia, Danumah,
  Akpa, Assoua Brou, Kassi (Cocoa4Future, EU DeSIRA / AFD).
- Archives used (the two smallest of the ten plots):
  - `plot_B03.tar.gz`, datafile 24397, 671,944,778 B, MD5
    `82fe490a46876f6533072e0efc5a5479`
  - `plot_B10.tar.gz`, datafile 24417, 707,913,048 B, MD5
    `ca232ad4ee7a890c0714a9ceeb7ff0ec`
- License: CC BY 4.0. The live Dataverse API reports `latestVersion.license`
  = `{name: 'CC BY 4.0', uri: 'http://creativecommons.org/licenses/by/4.0'}`
  and `versionState` RELEASED. All files are unrestricted, with no terms of
  use or access and no access request. `download.sh` re-checks the license,
  release state, sizes and MD5s on every run.

## Shape and conversion

Each natural record is one capture of the P4M NIR camera (840 nm, SensorIndex
5): a baseline little-endian TIFF (1600x1300, BitsPerSample 16, Compression
1, one 4,160,000-byte strip), stored in `Image multi/DJI_xxxx.TIF` inside the
plot archive. The band is chosen from the DJI XMP
(`drone-dji:BandName` = `Camera:BandName` = NIR), never from the filename. In
practice the filename suffix always agreed (0 mismatches), and both plots have
equal counts for all five bands (50x5 and 52x5).

After the layout is validated, the strip is copied unchanged as 1300x1600
row-major little-endian uint16. The stored values carry 10 significant bits,
MSB-aligned: value = code << 6. DJI calls the sensor 12-bit, but the TIFF
stores 10 significant bits. Black level is 4096 (= code 64) in both TIFF
tag 50714 and the XMP. There is no right shift, no black-level subtraction
and no radiometric or vignetting correction. Any value with one of the low 6
bits set is fatal in both build and verify. The other four bands and the RGB
JPEGs are excluded.

## Accepted output

- Frames: 102 (plot_B03 50, plot_B10 52); 0 skipped
- Primary values: 212,160,000 (2,080,000 per frame)
- Primary bytes: 424,320,000
- Value range: 4352..61376 (codes 68..959); bitwise OR of all values `0xFFC0`
- Distinct values per frame: 767..845; largest single-value share 0.61 %
- Pixels >= 65280 (near full scale): 0; pixels below black level: 0
- Flight: 2022-05-05 14:07:57 to 14:46:17, relative altitude 79.8..80.9 m,
  one drone ID, sensor gain 1.0, exposure 870..1367 µs
- Download: 1,379,857,826 B (two pinned archives)

Known caveat: the survey was flown with 70 % side and 80 % front overlap, so
neighbouring frames share scene content. They are still distinct captures
(see below).

Ledger note: the scout card and ledger title still say "12-bit MSB-Aligned
... Plot B03". The accepted recipe is 10 significant bits MSB-aligned from
plots B03 and B10; the manifest and README are correct.

## Judge checks

- `python3 tools/autocollect/gate.py staging/cirad_cocoa_p4m_nir_raw_frames_u16`:
  PASS, no warnings (102 samples, median 2,080,000 values).
- `bash staging/.../verify.sh`: run by the judge, passed in 35 s (frames=102,
  skipped=0, primary_bytes=424,320,000). It re-derives every frame with its
  own zlib tar walker and TIFF reader and compares bytes, sha256, index,
  skip list and manifest scope.
- `scripts/selftest.py` under `python3 -I`: ok. build.sh, verify.sh and the
  helper libraries make no network calls, and there are no credentials.
- Bytes: I read 8 frames from both plots with `array('H')`:
  - every frame has OR = 0xFFC0, with zero values having any of the low 6
    bits set;
  - the pooled codes are dense from 79 to 952 (only 27 sparse extreme codes
    missing);
  - mean neighbour |Δ| is about 1,450 both horizontally and vertically,
    against about 9,500 for random pairs and about 9,000 at a wrong 1,300
    stride, which confirms 1300x1600 row-major;
  - corners are darker than centres (vignetting), as expected for raw
    frames.
- Near-duplicates: over all 102 frames, at 40,000 fixed positions, the
  smallest pairwise mean |Δ| is 4,413 (consecutive B03 frames 0435/0445),
  against about 7,900..8,900 for unrelated frames. There are 102 distinct
  sha256 and 102 distinct capture UUIDs.
- Rights: the Dataverse metadata JSON was fetched live, confirming CC BY 4.0,
  RELEASED, unrestricted files and the pinned sizes and MD5s.
- Novelty: `novelty.py --url` (both datafile URLs and the host) and
  `--terms`, plus `--type/--instrument/--archive` (0/0/0), found no prior
  ingestion of this source at any width, locally or downstream.
