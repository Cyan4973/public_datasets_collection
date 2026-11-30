# FAIR-MAST RGB visible-bremsstrahlung camera shot movies (uint16)

Complete movies from the MAST tokamak's **RBG 2-D multi-colour visible
bremsstrahlung camera** (`rgb`, IPX-VGA210LCFN, Fujinon f/0.85 lens), as
published by UKAEA in the FAIR-MAST level-1 Zarr archive. One sample is the
whole `rgb/data` array of one discharge: 99 frames x 480 x 640 pixels,
12-bit counts stored as native little-endian uint16 (60,825,600 bytes).

## Source and license

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/`
  (public S3-compatible bucket, anonymous GET; documented at
  https://ukaea.github.io/fair-mast/).
- License: CC BY-SA 4.0. The site's License section says: "Except where
  otherwise noted, the data hosted in the archive, the contents of the
  metadata database, and the content of this site is licensed under a
  Creative Commons Attribution-ShareAlike 4.0 International License."
  Cite FAIR-MAST (Jackson et al., SoftwareX 27, 2024; IEEE TPS 2025,
  doi:10.1109/TPS.2025.3583419).
- Value provenance: the original MAST IPX-1 camera files (`rgbNNNNNN.ipx`)
  used a JP2 codec (`codex: JP2` in `.zattrs`). The emitted values are the
  FAIR-MAST level-1 pixels as published (`units: pixels`), copied unchanged
  from `rgb/data`; nothing is re-derived from the IPX files.

## Homogeneity and selection

Every pinned shot has the same camera configuration, checked on
`rgb/.zattrs` during discovery, download and build: shape `[99,480,640]`,
`depth 12`, `exposure 9090` us, `gain [6,0]`, `offset [202,208]`, `filter SW/B/B`,
`view Sector9U`, `is_color 0`, no binning, camera `IPX-VGA210LCFN`. It also
has the same array layout (`<u2`, C order, chunks `[25,120,160]`,
Blosc LZ4 with byte shuffle). Shots with other settings (e.g. 26000:
4545 us, 186 frames) are skipped. So are shots without `rgb` (e.g. 25000,
28500, 30000). The other MAST cameras (`rgc`, Photron `rba`/`rbb`,
colour `rco`) are excluded.

Shots whose black-level `offset` is `[100,72]` instead of `[202,208]` are
also excluded. In those shots 20-30% of pixels clip to zero, which is a
different digitization regime (297 shots in 2011).

`discover.sh` documents the selection, using metadata probes only plus one
centre chunk per tried shot. Of the 4,547 listed shots in [24000, 29500),
3,456 have an `rgb` group and 2,267 have the pinned settings. These 2,267
shots are split into 15 windows of equal rank width. In each window the
first shot (ascending) is taken that has the pinned `.zarray` layout, the
full 64-chunk set, and a lit centre chunk (`1.1.1`: max >= 2048 DN,
mean >= 50 DN). The lit-chunk condition skips the many no-plasma or dark
movies, whose frames sit at about 7-10 DN. Equal rank windows, rather than
equal shot-number bins, keep all 15 picks inside the stretches where the
pinned configuration exists. There is no `rgb` at 25100-25500, and only
other shapes or offsets at 25500-26930.

The realized spread is five shots from January-March 2010 (24021-24896),
seven from October 2011 to January 2012 (27251-28282), and three from
June-July 2013 (28901-29285). Two fields vary across these epochs and are
recorded in `selected_shots.tsv` but not pinned. One is the lens string:
`Fujinon f/0.8` in 2010, `f/0.85` in 2011-12 and `f/1.4` in 2013, most likely the
same Fujinon f/0.85 lens at a different aperture setting (the archive does not say). The other is
`pre_exp`, 1000 in 2010 and 9090 later. The aperture scales the collected
light the way plasma brightness does. The camera, digitizer depth, gain,
offset and exposure, and therefore the DN lattice and dark level (about 7-10 DN), are the
same for all 15 shots.

`selected_shots.tsv` lists the shots. `sources.tsv` pins all
990 objects (size and MD5, which equals the S3 ETag):
`rgb/.zattrs`, `rgb/data/.zarray` and the 64 chunks per shot,
465,111,504 bytes in total.

## Conversion

`scripts/blosc_lz4.py` decodes Blosc1 frames (header version 2, LZ4 codec
1, byte shuffle, typesize 2, blocksize 262144). Full blocks hold one LZ4
stream per byte plane. The short final block (960000 = 3 x 262144 + 173568)
holds a single stream. A stream whose csize equals its raw size is stored
raw (common for the noisy low-byte plane). It uses liblz4 via ctypes, with a
pure-Python LZ4 block decoder as the independent path. Its self-test covers
split, dont-split, stored streams, the leftover block, odd trailing bytes,
memcpy'd frames, reversed block order and corrupt-frame rejection, on both
LZ4 paths.

`scripts/fairmast_rgb.py build` places chunk `(t,y,x)` into the C-order
`(99,480,640)` array. Frames run from `t*25` (the last time chunk holds 24
real frames plus one padding frame, which is dropped), rows from `y*120`,
and columns from `x*160`. The output is one raw little-endian uint16 file
per shot:
`samples/fairmast_rgb_bremsstrahlung_camera_u16/rgb_camera_frames_u16/shot_NNNNN.bin`.

Checks (build and verify):
- values <= 4095 (12-bit)
- not dark: max >= 1024 and at least 10 frames with mean >= 25 DN
- not degenerate: >= 256 distinct values
- exact sizes
- no duplicate samples

Zero pixels are genuine camera output and kept. Movies do contain dark
frames before and after the plasma; they are part of the natural record.
In the realized build 6-22% of each movie's pixels are 0. Most of these zeros
sit in the dark frames, where read noise around the black level clips to 0
(13-28% of pixels in frame 0). Lit frames have 0-3% zeros, mostly at the top
and bottom edges (checked on shots 24021, 24726 and 28901).

`verify.sh` re-decodes every chunk with the pure-Python LZ4 path. It uses
separate placement code and byte-compares each sample. It also re-checks
the index fields, the statistics, and the manifest's `sample_count` and
`total_size_bytes`.

## Realized scope

15 samples, one per shot, each a 99 x 480 x 640 uint16 movie
(30,412,800 values, 60,825,600 bytes): 456,192,000 values and 912,384,000
bytes in total, under the 1 GB cap. The download is 465,111,504 bytes
(Blosc/LZ4 compresses the 12-bit movies about 2x). Each movie spans the
whole discharge, with dark pre- and post-plasma frames at about 7-10 DN
and saturating features near 4050 DN.

## Run

```bash
bash staging/fairmast_rgb_bremsstrahlung_camera_u16/download.sh
bash staging/fairmast_rgb_bremsstrahlung_camera_u16/build.sh
bash staging/fairmast_rgb_bremsstrahlung_camera_u16/verify.sh
```
