# bbbc030_cho_dic_images_u8

All 60 differential interference contrast (DIC, Nomarski) microscopy images of
the Broad Bioimage Benchmark Collection set **BBBC030v1**: unstained Chinese
Hamster Ovary (CHO) cells at the time they start attaching to the dish,
imaged on an Olympus Cell-R microscope with a 20x lens. One raw `uint8`
1376x1032 image (1,420,032 values, row-major, top row first) per sample.

- Landing page: https://bbbc.broadinstitute.org/BBBC030
- Archive: https://data.broadinstitute.org/bbbc/BBBC030/images.zip
  (51,142,753 bytes, Last-Modified 2016-01-06)
- Licence: CC BY 3.0 Unported, "by Peter Horvath and Krisztián Koós"
  (sentence quoted from the landing page and checked by every script run).
- Citation: Koos, K., Molnár, J., Kelemen, L., Tamás, G., & Horvath, P. (2016).
  DIC image reconstruction using an energy minimization framework to visualize
  optical path length distribution. *Scientific Reports*, 6.

## What is collected

| series | values | samples | bytes |
|---|---|---|---|
| `cho_dic_intensity_u8` (primary) | 1376x1032 uint8 per image | 60 | 85,201,920 |

The DIC intensity encodes the gradient of optical path length along the shear
axis: cells appear as relief-like bright/dark edges on a flat mid-gray
background (cho08: mean 74.8, std 6.4, modal value 76 covering 16 % of
pixels, 0.02 % zeros, no 255).

### Lossless single-plane de-duplication

The PNGs are stored as 8-bit RGB (colour type 2) with the gray value
triplicated. Build and verify assert **R == G == B for every pixel of every
image** and then emit the G plane. This removes two identical copies; it is
not a colour conversion and changes no value. An image failing the assertion
would be dropped and recorded in `filtered/<id>/ingest_stats.json`, never
converted and never emitted as three planes. Gray PNGs (colour type 0), if
any, are emitted as is.

### Not collected

- `ground_truth.zip` (hand-segmented contours): not downloaded.
- `__MACOSX/` AppleDouble resource forks inside `images.zip`: skipped.
- Other BBBC DIC sets (BBBC003, BBBC009, BBBC019, BBBC028) are different
  specimens and microscopes and are deliberately not merged.

## Pipeline

- `download.sh`: fetches the landing page (licence check) and `images.zip`
  (resumable curl). Rejects the archive unless its size, the SHA-256 of its
  central directory (which pins every member's name, CRC-32 and size), each
  member's CRC-32, the exact member set `images/cho01..cho60.png` and each
  PNG header (1376x1032, 8-bit) check out. Prints the whole-file SHA-256 for
  pinning.
- `build.sh`: runs the synthetic self-test, re-checks the licence page, then
  `scripts/bbbc030.py build`: strict pure-stdlib PNG decode (chunk CRCs,
  filters 0-4), per-pixel gray assertion, degenerate/duplicate checks, writes
  `samples/<id>/cho_dic_intensity_u8/choNN.bin`, `index/<id>/samples.jsonl`
  (with per-sample min/max/mean/std/distinct/modal/zero/saturated fractions
  and order-0 entropy) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: self-test, then `scripts/bbbc030_verify.py`: an independent
  re-derivation (hand-parsed ZIP + raw inflate, separate PNG parser and
  flat-buffer unfilter, per-pixel gray check) that byte-compares every
  sample and recomputes every index field, skip list and manifest count.

Pure Python standard library; decode takes about 1 s per image in build and
2 s in verify.

## Realised build (2026-11-30)

- 60/60 images emitted, 0 skipped; every image is colour type 2 and passed
  the per-pixel R==G==B assertion.
- Every image spans 0..254 with 254-255 distinct values; 255 never occurs.
  The histograms are smooth (no comb gaps from rescaling) except for small
  end spikes, about 140 px at 254 and about 240 px at 0 per image
  (zero fraction at most 0.023 %). These look like clipping at the ends of
  the source's 8-bit mapping.
- The modal value lies between 76 and 110 and covers 11-16 % of pixels
  (at most 16.1 %, cho08); backgrounds differ from image to image.
- Build about 45 s, verify about 100 s.

## Pins (finalised from the first verified download/build, 2026-11-30)

- `images.zip` SHA-256
  `a6c3e4e5b22e959aef2d003d4b2112e18cdc45116af9ec49dd827b26d7c3df0c`:
  `ZIP_SHA256` in `scripts/bbbc030.py` and `scripts/bbbc030_verify.py`, and
  `sha256` of the `images_zip` resource in `manifest.toml`.
- Aggregate sample digest
  `9da8201a233e691f7f544ac4e71785f5d365a646b3ae14cafd79db69cc9a287a`:
  `AGGREGATE_SHA256` in `scripts/bbbc030_verify.py`.
