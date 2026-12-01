# PV cell near-IR electroluminescence images (PV_EL_HDR_BW_Test_DB v1), uint8

Source: Mendeley Data `pxyzzkbs4b` version 1, "PV_EL_HDR_BW_Test_DB"
(Polenghi, Sala, Ogliari, Caldelli, Loconsole, Valente, Vandone; published
2026-02-09; doi:10.17632/pxyzzkbs4b.1), CC BY 4.0.

## What is collected

**79 of the 84 near-infrared electroluminescence (EL) images** in the
`images/EL` folder. Each sample is one image, decoded from its 8-bit PNG and
written row-major as raw `uint8` at its native size (2943-2997 x 2542-2594
pixels, about 7.6 M values). The output is 79 samples and 599,551,141 bytes.
All 84 files are downloaded and checked. Five are excluded for the reasons
given under "Excluded EL frames" below.

EL imaging drives a solar cell in forward bias (here 6.8 V, 0.7-0.9 A) and
photographs the band-to-band recombination glow of the silicon. Bright pixels
are active, well-connected silicon. Dark pixels are cracks, disconnected or
inactive regions, busbar and finger shadows, soiling, and the background
around the cell. The camera is an IDS U3-36P0XCP monochrome sensor behind a
MidOpt BP800 band-pass filter (2x2 binning, 1 s exposure, gain 5). The authors
rectified and cropped every frame with HALCON (`_rt_cr`), which is why sizes
vary a little from image to image. The values are camera DN and are not
radiometrically calibrated.

## Scope (stated plainly)

- **Two physical cells only**: CellID `0.1` (damage states D01-D32 plus
  3 soiling states S1-S3, 35 emitted images) and `0.2` (D00-D41 without D28,
  plus S1-S3, 44 emitted images). These are small 4.5 Wp polycrystalline panels (DAUERHAFT
  AP130X150MM, 130 x 150 mm).
- The emitted images are separate acquisitions taken after successive,
  cumulative damage steps (dents, scratches, cuts, cracking, coating melting,
  soot, soiling, ...). Consecutive frames of one cell look alike by design.
  Apart from the one excluded duplicate (`0.2_D28`), they are not copies: in a probe of `0.1_S2` against `0.1_S3`
  (same 2970x2560 size), 82 % of pixels differ, 16.5 % by more than 4 DN, and
  the mean absolute difference is 2.8 DN. Build and verify reject any two
  samples with identical pixels.
- This is not a survey of many modules or a field EL inspection set. It is a
  laboratory damage-progression series on two cells.
- Version 1 is pinned. The deposit says more images may be added in later
  versions, but this recipe does not follow them.

## Excluded EL frames (found at the first build)

- **`0.2_D28` duplicates `0.2_D27`.** Its pixels are identical; the two PNG
  files differ only in 6 bytes of the `tIME` chunk. Most likely the same
  acquisition was uploaded twice. D28 is downloaded and decoded but not
  emitted. Build and verify both require it to stay pixel-identical to D27.
- **4 no-EL dark frames: `0.1_D33`, `0.1_D34`, `0.1_D35`, `0.2_D42`.** These
  are the last damage states of each cell, where the cell emits no
  electroluminescence at all. Mean below 1 DN; 0.005-0.011 % of pixels are
  above 10 DN, and the rest is dark noise at values 0-3 (`0.2_D42` is 53 %
  zeros). What they record is sensor noise, not an EL image, so they are not
  emitted. Policy: a frame is dark when fewer than 1 % of its pixels exceed
  10 DN. Build and verify require that this rule selects exactly the four
  pinned names. Every emitted frame has at least 38 % of pixels above 10 DN,
  so there is a wide gap between the two groups. All four happen to be
  among the Adobe-re-saved RGBA files; that does not change the decision.

## Excluded material

- `images/BW` holds near-IR reflectance images from the same camera without
  bias, and `images/HDR` holds visible-light images from a LUCID Triton
  camera. Both are other modalities. They are not downloaded or emitted.
- `ELPV_DATA_*.CSV` (electrical measurements, text descriptions and damage
  bounding boxes) is not downloaded. `FILE_INFO.CSV` is downloaded only to
  cross-check width, height and the "8 bit" flag of every EL file.

## PNG encodings

- 74 files are 8-bit grayscale (colour type 0); 73 are emitted.
- 10 files (`0.1_D06`-`D09`, `0.1_D33`-`D35`, `0.2_D40`-`D42`) were re-saved
  through an Adobe tool (XMP `iTXt`) as 8-bit RGBA. 6 are emitted; the other 4
  are the dark frames above. Probing `0.1_D06` showed
  R == G == B on every pixel and alpha 255 everywhere. Build and verify both
  enforce this for every pixel of all 10 files, then keep one channel. Any
  violation stops the build; no colour-to-gray conversion is ever applied.
  These files are also somewhat larger (2978-2997 x 2585-2590). Note that a
  re-save could in principle have adjusted levels; we cannot detect that, and
  their value statistics look like the gray-native frames (probe `0.1_D06`:
  0-172, modal value 6 at 3.1 %).
- Ancillary chunks seen: gAMA, pHYs, tIME, iTXt, sRGB. They are ignored, and
  values are never gamma-corrected.

## Value character

Realized output: per-frame mean 12.2-75.4 DN, at least 94 distinct values per
frame, and a modal fraction of at most 19.5 % (`0.2_D33`). The modal value
is usually a dark background level (1-6). Most frames use only the lower part
of the byte range (max typically 130-245), because current was kept below nominal to
avoid saturation. The exception is the late `0.2` series: `0.2_D35`-`D41` grow
brighter and clip at 255 on 0.2 %, 1.7 %, 2.1 %, 6.3 %, 9.3 %, 14.4 % and
12.7 % of pixels. That clipping is in the stored data, so those frames are
kept as published. Mean brightness falls over each cell's damage series
(about 31 to 12 DN for `0.1`). Build and verify fail on any frame with a
modal value above 50 % or fewer than 32 distinct values.

## How resources were resolved

1. `GET https://data.mendeley.com/public-api/datasets/pxyzzkbs4b?version=1`
   gives the id, version 1, DOI and `data_licence.short_name = "CC BY 4.0"`.
2. `GET .../files?folder_id=0e5a3547-e5fd-47ba-85f7-397b5880ee7d&version=1`
   gives the 84 EL files with file id, size and sha256 (204,456,870 bytes in
   total).
3. A 256-byte range GET of each file's `file_downloaded` URL (which redirects
   to signed S3 storage) gave the IHDR width, height and colour type.
   `FILE_INFO.CSV` agrees on width and height for all 84 files.
4. All of this is pinned in `scripts/el_pins.tsv`. `download.sh` re-fetches
   both API documents and fails if the licence or the EL listing has changed
   in any way.

## Scripts

- `download.sh`: fetches the two API JSONs (validated, not hash-pinned), six
  small documentation files (sha256-pinned), and the 84 EL PNGs (resumable
  curl with stall limits, sha256 and IHDR checked) into
  `$DATA_DIR/downloads/<id>/`. Expected download size: about 204.6 MB.
  The driver run on 2026-11-30 fetched 204,575,200 bytes in 90 s.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/pvel_build.py`
  (decoder A, `scripts/pvel_png.py`). It writes
  `$DATA_DIR/samples/<id>/pv_cell_el_nir_u8/<stem>.u8`,
  `$DATA_DIR/index/<id>/samples.jsonl` (shape, cell and damage IDs, source
  file id and sha256, colour type, min/max/distinct/modal/mean) and
  `$DATA_DIR/filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/pvel_verify.py`, which
  re-decodes every PNG with an independently written decoder B,
  byte-compares the samples, recomputes the index fields and statistics,
  applies the same degeneracy policy, re-proves both pinned exclusions,
  and checks the directory contents, the manifest totals and the pinned
  aggregate SHA-256.

Logs go to `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.

## Attribution

Polenghi M., Sala V., Ogliari E., Caldelli R., Loconsole C., Valente A.,
Vandone A., *PV_EL_HDR_BW_Test_DB* (Version 1) [Data set], Mendeley Data,
2026, doi:10.17632/pxyzzkbs4b.1. Licensed CC BY 4.0. Changes: the PNGs were
decoded to raw 8-bit pixel arrays, and the RGBA-encoded gray files were
reduced to one channel.
