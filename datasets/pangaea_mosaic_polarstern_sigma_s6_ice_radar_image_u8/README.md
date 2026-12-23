# pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8

8-bit **X-band marine (ice) radar images** from RV Polarstern during the MOSAiC
drift, October 2019 to October 2020. The Sigma S6 digitiser on the ship's
navigation radar writes a scan-converted image about every 5 minutes. Each
image is a north-up 1024x1024 Cartesian raster centred on the ship, with
about 3 nmi (5.5 km) range. It shows floes, ridges, leads, open water and
sea clutter. Value 0 (GDAL_NODATA) fills only the corners outside the range
circle. The blind sector, where the ship's own structures block the beam, is
not zero. It is a wedge of noise-floor values (10-12) that turns with the
ship's heading.

Source: five PANGAEA datasets, one per leg, CC BY 4.0. They share the
first and last two authors, but the second author differs on every leg. Cite
each one exactly as the `Citation:` line of its `?format=textfile` header:

- PS122/1: Krumpen, Thomas; Haapala, Jari; Krocker, Ralf; Bartsch, Annekathrin
  (2021): Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN during
  cruise PS122/1 [dataset]. Alfred Wegener Institute, Helmholtz Centre for
  Polar and Marine Research, Bremerhaven, PANGAEA,
  https://doi.org/10.1594/PANGAEA.929434
- PS122/2: Krumpen, Thomas; Itkin, Polona; Krocker, Ralf; Bartsch, Annekathrin
  (2021): Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN during
  cruise PS122/2 [dataset]. Alfred Wegener Institute, Helmholtz Centre for
  Polar and Marine Research, Bremerhaven, PANGAEA,
  https://doi.org/10.1594/PANGAEA.929435
- PS122/3: Krumpen, Thomas; Hutchings, Jennifer K; Krocker, Ralf; Bartsch,
  Annekathrin (2021): Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN
  during cruise PS122/3 [dataset]. Alfred Wegener Institute, Helmholtz Centre
  for Polar and Marine Research, Bremerhaven, PANGAEA,
  https://doi.org/10.1594/PANGAEA.929438
- PS122/4: Krumpen, Thomas; von Albedyll, Luisa; Krocker, Ralf; Bartsch,
  Annekathrin (2021): Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN
  during cruise PS122/4 [dataset]. Alfred Wegener Institute, Helmholtz Centre
  for Polar and Marine Research, Bremerhaven, PANGAEA,
  https://doi.org/10.1594/PANGAEA.929439
- PS122/5: Krumpen, Thomas; Spreen, Gunnar; Krocker, Ralf; Bartsch,
  Annekathrin (2021): Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN
  during cruise PS122/5 [dataset]. Alfred Wegener Institute, Helmholtz Centre
  for Polar and Marine Research, Bremerhaven, PANGAEA,
  https://doi.org/10.1594/PANGAEA.929440

| leg | DOI | images in leg | selected |
|-----|-----|--------------:|---------:|
| PS122/1 | [10.1594/PANGAEA.929434](https://doi.org/10.1594/PANGAEA.929434) | 19,760 | 37 |
| PS122/2 | [10.1594/PANGAEA.929435](https://doi.org/10.1594/PANGAEA.929435) | 19,886 | 36 |
| PS122/3 | [10.1594/PANGAEA.929438](https://doi.org/10.1594/PANGAEA.929438) | 28,175 | 51 |
| PS122/4 | [10.1594/PANGAEA.929439](https://doi.org/10.1594/PANGAEA.929439) | 17,582 | 32 |
| PS122/5 | [10.1594/PANGAEA.929440](https://doi.org/10.1594/PANGAEA.929440) | 10,168 | 20 |

One sample = one complete image: 1,048,576 uint8 values, row-major as
stored (row 0 = north edge). 176 samples, 184,549,376 bytes in total.

## License

Each leg's `?format=textfile` header reads `License: Creative Commons
Attribution 4.0 International (CC-BY-4.0) (URI:
https://creativecommons.org/licenses/by/4.0/)`. `download.sh` re-fetches all
five headers and fails unless that exact line is present. Single files are
anonymous. Only the `allfiles.zip/tar` bundle needs a PANGAEA account, and it
is not used.

## Selection (`scripts/s6_select.py`, pinned in `files.tsv`)

1. Parse each leg's data matrix (Date/Time, Latitude, Longitude, Binary)
   after the `/* ... */` header.
2. Keep only canonical names `S6_OUT0_YYYYMMDD_HHMMSS.tif` whose stamp equals
   the Date/Time column. The matrices also list a few temporary names such as
   `..._copying` and `.S6_...tif.XXXXXX`, plus 3 duplicate rows in PS122/4;
   these are dropped.
3. Keep days whose day index since 2019-10-02 is even (every second day). On
   each such day, take the image nearest 12:00:00 UTC (ties go to the earlier
   one).
4. Skip days without images and do not pad. For example, PS122/5 has no
   images from 2020-08-20 to 2020-09-01.

Result: 176 images. 168 are within 1 h of noon. The other 8 are partial days
at leg starts and ends (up to 6.2 h from noon). `files.tsv` pins leg,
PANGAEA id, time, position, file name, URL, size (1,051,674 bytes) and the
SHA-256 of each TIFF (column 10, `sha256`). The files are static archive
objects (Last-Modified 2021-03), so the content pin is stable. Both
`download.sh` and `build.sh` re-derive the selection from the matrices and
require an exact match.

Scope note: 12 images were taken south of 80°N. These are in Isfjorden or
near Svalbard at leg changes, and in the Fram Strait after the floe broke up
in late July 2020. Some of them show land or open-water sea clutter. They
come from the same radar, product and geometry, so they stay in the family
as natural variation of the drift.

## Download (`download.sh`)

Files sit on PANGAEA tape. Until a file is restored, any request returns
HTTP 503 with an HTML "Please wait..." page (`Retry-After: 2`). During
probing, about 2.3 files/min came online once restores were queued.

0. Fetch the five leg data matrices (`?format=textfile`). This endpoint is
   overloaded: on 2026-12-23 it answered a generic HTML 503 to about 3 of 4
   requests, so each matrix is retried up to `MATRIX_ATTEMPTS` (80) times,
   `MATRIX_SLEEP` (15 s) apart. A matrix kept from an earlier run is reused if
   it still passes the license check.
1. Send a one-byte range GET for every pending file to queue its restore.
2. Poll in rounds. Each round makes one `curl -fL -C -` GET per pending file,
   with `--speed-limit 1024 --speed-time 120` and no `--max-time`. After a
   round, sleep `ROUND_SLEEP` (120 s), within a wall-clock budget for
   the whole run, `TOTAL_BUDGET` (5.5 h; the driver allows 6 h).
   `--fail` drops 503 bodies, so an HTML page is never stored. Curl's
   `--retry` is deliberately not used here: it would sleep on every 503.
   The rounds are the retry mechanism.
3. Accept a file only if it is exactly 1,051,674 bytes, matches its pinned
   SHA-256 and passes the full TIFF invariant check. The same three checks
   decide whether a file kept from an earlier run is reused. Files not listed
   in `files.tsv` are removed. `build.sh` and `verify.sh` check the SHA-256 of
   every source file again.

Expected download: 185,094,624 bytes of TIFFs plus about 6.7 MB of matrices,
191,859,835 bytes in total (measured with an offline stub run).

## Decode (`scripts/s6_tiff.py`, stdlib only)

Every file must satisfy all of these invariants. If any file differs, the
build stops; nothing is remapped:

- little-endian classic TIFF with one IFD
- 256/257 = 1024x1024, 258 = 8, 259 = 1 (uncompressed), 262 = 3 (palette),
  277 = 1, 278 = 8 rows/strip, 284 = 1
- 128 StripOffsets/StripByteCounts of 8192 bytes each (sum 1,048,576). In the
  probed files the raster starts at byte 3098, contiguous.
- 320 ColorMap = 768 SHORTs with R = G = B = i*257 for every i, the identity
  grey ramp. A plain `i` ramp is also accepted, but all probed files use
  `i*257`. This is why the palette index is the intensity.
- 42113 GDAL_NODATA = `"0"`.

The 128 strips are concatenated in order and written unchanged. The
GeoTIFF tags (ModelPixelScale: latitude step 9.765625e-05°/px, longitude step
varying with latitude; ModelTiepoint: upper-left lon/lat; WGS 84) and
HostComputer `sigmaS6` are copied into `samples.jsonl` as metadata only.

The decoder self-test builds synthetic TIFFs with this layout, with strips
stored in reverse and in forward order and both ramp variants, and requires a
byte-exact round trip. It also requires rejection of a broken colormap, a
non-zero nodata value, RowsPerStrip 16, a big-endian header, a truncated file
and a wrong file size.

## Values

- Value 0 is GDAL_NODATA. It fills only the four corners outside the
  ~511.5 px range circle: geometrically 21.62 % of the image, 21.78 % with
  the rim pixels at r of 510 px or more. In 167 of 176 images,
  `zero_fraction` is exactly 0.217761. The other 9 images have up to 194
  more zero pixels (maximum 0.217946), isolated zero echoes inside the disc.
  The zeros stay in place as part of the native raster.
- The blind sector is not zero. The PANGAEA abstract describes a "sector
  without information", blocked by ship facilities. In the bytes it is a
  wedge of about 70-80° whose pixels sit at the receiver noise floor, values
  10-12, mostly 11. Measured beyond 100 px from the centre, the wedge spans
  about 285-5° in `S6_OUT0_20191201_120119` and about 185-260° in
  `S6_OUT0_20200419_120101`. In those wedges, 10-12 make up 99 % of pixels
  and 11 alone about 73 % / 79 %. The image is north-up, so the wedge turns
  with the ship's heading. It is native output and is kept unchanged.
- Inside the disc: the most frequent values are 9-17 (clutter/level
  ice), the per-image median non-zero value is 11-32, and floe, ridge and
  land echoes reach up to 181-255. Each image has 167-256 distinct
  values.
- Build and verify both reject: constant images, any image where one value
  fills 80 % or more, and images with fewer than 16 distinct non-zero values.
  Verify also requires the zero fraction to be in [0.15, 0.5] and every image
  to be distinct by sha256.

## Verify (`scripts/s6_verify.py`, independent of the build module)

The verifier uses its own IFD reader. It re-checks the invariants,
re-assembles each raster from the source TIFF, and requires a byte-exact match
with the emitted sample. It also re-checks the index fields, sha256, min/max,
zero fraction, the fill and degeneracy rules, the manifest
`sample_count`/`total_size_bytes`, and that no sample files are stray or
missing.

## Breadth (Strict v2)

`zlsim.py gate` on the full 176-image build (2026-12-23) gave the verdict
**STRONG**, not redundant, with no sibling clones and no fill warnings. The
best ratio was 2.77 (`zl.sparse_num`), the production gap -0.5 %, and the
mode share 0.39. Nearest families: `meped_tel90_p1_codes_u8` (fdist 0.41,
d_bf 0.03), `mast_iue_swp_raw_image_u8` (0.43) and
`idc_tcga_sbu_til_..._probability_map_u8` (0.44). None comes within the
fdist 0.15 threshold. The closest radar and SAR families (Navtech polar,
Cassini BIDR, FMI PPI) are not among the nearest 10. An earlier run on 7
probe images gave OK, with nearest fdist 0.36.

## Caveats

- The images are the radar processor's scan-converted Cartesian output, not
  the raw polar video. That output is the archived native product, but it is
  resampled.
- The zero mask outside the circle is identical in every image (same
  geometry). This is expected, but it means about 22 % of each sample is a
  fixed pattern.
- Each image also has a noise-floor wedge of about 70-80° (values 10-12),
  the blind sector, at a heading-dependent position. It is low-information
  native content and is kept as stored.
