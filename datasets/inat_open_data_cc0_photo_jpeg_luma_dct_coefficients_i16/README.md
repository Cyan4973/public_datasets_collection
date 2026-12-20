# iNaturalist Open Data CC0 photos: quantized luma JPEG DCT coefficients (int16)

One primary series, `inat_q95_luma_dct_coefficients_i16`: for each of 96 CC0
iNaturalist research-grade observation photos, the complete array of quantized
luma (Y) 8x8 DCT coefficients stored in the photo's `original.jpg`, written as
native int16 little-endian (libjpeg `JCOEF`), one photo per sample.

## Source and license

- Bucket: `https://inaturalist-open-data.s3.amazonaws.com/photos/<photo_id>/original.jpg`
  (AWS Open Data Registry, `arn:aws:s3:::inaturalist-open-data`).
- License: the registry YAML says *"Creative Commons or Public Domain (CC0),
  varying by image"*. The iNaturalist open-data README says *"Photos with a CC0
  license can be attributed as '[observer name, or observer login], no rights
  reserved (CC0)'"*. The license is set per photo, and photos within one
  observation can differ. `discover.py` therefore checks the photo-level
  `license_code == "cc0"` of every selected photo, not the observation's
  `photo_license` filter. Observer logins are kept in `sources.tsv` for optional
  attribution.

## Selection (`discover.py`, run once on 2026-12-20, output `sources.tsv`)

- iNaturalist API v1 `/observations?photo_license=cc0&quality_grade=research&created_on=<date>`,
  ascending id with `id_above` keyset paging, for 24 creation dates (the 1st and
  15th of every month of 2025). The first 4 qualifying photos per date are kept,
  which gives 96 photos.
- A photo qualifies if it meets all of the following:
  - its photo-level license is `cc0`
  - it is not hidden or flagged
  - its API url ends in `/square.jpg`, so the original is `original.jpg`; legacy
    `.jpeg`/`.png` uploads are excluded
  - its API dimensions are 1536x2048 or 2048x1536
  - it is the first such photo of its observation, and its observer has no other
    photo in the set
  - its taxon is not in genus Homo
  - a 32 KiB header range GET shows baseline SOF0 at 8-bit precision, 3
    components with Y 2x2 / Cb 1x1 / Cr 1x1 sampling, a frame size equal to the
    API dimensions, and DQT tables 0 and 1 that are byte-identical to the pinned
    tables in `scripts/inat_regime.py`
  - its S3 ETag is a plain MD5
- **Encoder regime.** iNaturalist `original.jpg` files at 1536x2048 come from
  several encoders, which differ in quantization tables and chroma sampling.
  Most use all-ones (q100) tables at 4:2:0 or 4:4:4. Others carry
  camera-specific tables or the libjpeg Annex K standard tables scaled to
  quality 95 (luma zigzag row starts `2,1,1,1,1,1,2,1`). iNaturalist does not
  document which encoder (server-side resize or mobile-app resize) writes which
  file. The recipe pins the exact pair of q95 standard tables, 4:2:0 sampling,
  baseline SOF0 and the 1536x2048 frame. That gives one quantizer and one block
  layout. Coefficient statistics differ a lot between quantizers (about 57%
  zeros for q95 versus about 25% for all-ones). The Huffman tables vary per
  file (optimized), but they do not affect the coefficient values. During
  discovery only a small fraction of dimension-matching CC0 photos matched the
  pinned regime.
- Discovery stats (2026-12-20): the run read 51 API pages and 7,820
  observations, and range-checked the headers of 4,085 photo candidates.
  Rejections were 2,343 for different DQT tables and 1,646 for different chroma
  sampling, leaving 96 kept photos. The kept set has 96 distinct observers and
  96 distinct observations; 81 photos are portrait 1536x2048 and 15 landscape
  2048x1536; none uses DRI. Iconic taxa: Plantae 43, Insecta 23, Aves 10,
  Fungi 7, Arachnida 4, others 9. The source objects total 108,796,567 bytes
  (453,809 to 2,260,133 per photo).

## Conversion

`scripts/jpegcoef.py` is a pure-stdlib baseline JPEG entropy decoder that works
as follows:

- It parses DQT, DHT, SOF0, DRI and SOS.
- It splits the entropy-coded data at RSTn markers, checking their sequence and
  resetting the DC predictors at each one, and it unstuffs `0xFF00`.
- It decodes canonical Huffman symbols with 16-bit lookup tables: the DC
  category plus magnitude bits, and the AC run/size symbols with ZRL and EOB.
- It re-accumulates DC to absolute values.
- It decodes every MCU, including the Cb/Cr blocks, so that it stays in sync.
- It requires each restart interval to be consumed exactly (at most 7 one-bits
  of padding), followed by EOI.

Only the Y blocks are emitted. Each block is written as 64 values in the stored
zigzag order. Blocks are written in **native MCU order**: MCUs in raster order,
and within each 16x16 MCU the four Y blocks upper-left, upper-right, lower-left,
lower-right. This is the order in which the file stores them, so the blocks are
not in global block-raster order. Each sample has (W/8)*(H/8)*64 = 3,145,728
values (6,291,456 bytes).

Coefficients are not dequantized, inverse-transformed or color-converted. The
values are integers the file literally contains; only the lossless entropy
coding is undone. int16 is libjpeg's native coefficient type. Baseline 8-bit
coefficients reach about ±1024, so int8 cannot hold them. Probe photos span
about -630..690, with 1-2% of values outside the int8 range, mostly DC and
low-frequency AC.

## Validation

- `download.sh` checks the size, the MD5 (the pinned S3 ETag) and the JPEG
  magic of every photo. It then runs `inat_jpeg.py check`, which checks the
  pinned regime and a complete decode of each file, and records SHA-256 values
  in `download_plan.tsv`.
- `build.sh` runs the synthetic self-test, then decodes every photo with the
  LUT decoder (in parallel) and writes the samples and `samples.jsonl`.
- `verify.sh` re-decodes every photo with an **independent** bit-serial
  reference decoder (T.81 F.2.2.5 NEXTBIT and F.2.2.3 DECODE with
  MINCODE/MAXCODE/VALPTR; it shares no decoding code with the LUT decoder). It
  requires the following:
  - byte equality with the samples
  - the exact value count
  - index fields and the per-sample sha256, min and max match
  - manifest totals match the realized output
  - no duplicate samples
  - at least 64 distinct values
  - a zero fraction in (0.05, 0.97)
  - a non-degenerate DC plane inside ±1024
- `scripts/selftest_jpegcoef.py` builds synthetic baseline JPEGs directly from
  random coefficient blocks, using random canonical Huffman tables with code
  lengths 2-16. The cases cover 4:2:0, 4:2:2 and grayscale layouts, DRI with
  RSTn, ZRL and no-EOB blocks, and 0xFF stuffing. Both decoders must recover
  the coefficients exactly, and a truncated stream must make both fail.
- One-time external cross-check (2026-12-20, not part of the scripts). The
  emitted coefficients of photo 460833968 (landscape, first 1,500 MCUs) and
  photo 460794739 (portrait, first 800 MCUs) were taken through these steps:
  1. dequantize with the pinned luma DQT
  2. apply an orthonormal float 8x8 IDCT, add 128, round and clamp
  3. place each block using the documented MCU order (UL, UR, LL, LR)
  4. compare with the Y plane decoded independently by ffmpeg (libavcodec
     mjpeg, `-pix_fmt yuvj420p`)

  Over 588,800 pixels the maximum difference was 1 grey level and the mean
  absolute difference 0.016 to 0.018. That residual comes from IDCT rounding.
  The check confirms the coefficient values, the zigzag order and the
  within-MCU block order.

## Scripts

- `discover.py` resolves `sources.tsv` through the API and S3 range GETs, using
  curl. It is author-time only.
- `download.sh` fetches the 96 pinned objects, about 120 MB in total.
- `build.sh` and `verify.sh` work only from local files.
