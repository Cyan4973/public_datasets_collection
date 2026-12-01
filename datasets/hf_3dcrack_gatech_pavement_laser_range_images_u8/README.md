# 3DCrack v1: 3D line-laser pavement range images (uint8)

Range (depth) images of Georgia roadway pavement from the Georgia Tech Smart
City Infrastructure (SCI) Group's vehicle-mounted 3D line-laser pavement
imaging system, collected statewide over 10 years. Each image is 512 x 624
pixels (width x height) at about 4 mm/pixel, covering about 2.0 m x 2.5 m of
road. The images show aggregate macrotexture, crack grooves, joints and
wheel-path relief.

- Source: Hugging Face `THiNK327/3DCrack`, pinned revision
  `954cbf1c226c00f58f5a3b52fe532e0a982793c5`, archive `raw/3DCrack_v1.zip`.
  The authors describe this archive as the original, "provided unchanged",
  identical to the IEEE DataPort (doi:10.21227/2etq-xh36) and Zenodo releases.
- License: CC BY 4.0. Evidence comes from the dataset card front matter
  (`license: cc-by-4.0`) and its `## License` section. `download.sh`
  re-fetches the pinned card and checks its hash and licence text.
- Citation: Zhang et al., *3DCrack: A 3D Laser-Scanned Pavement Crack
  Segmentation Dataset*, IEEE DataPort 2025, doi:10.21227/2etq-xh36, and
  arXiv:2508.10256.

## What is emitted

One series, `pavement_range_image_u8` (primary, `native_numeric`).

- One sample per range image, written row-major as 624 rows x 512 columns of
  raw uint8. Each sample is 319,488 bytes.
- All Train, Val and Test `img/*.png` members are included. The 382
  crack-free images are the same material, so they are kept.
- Two published files are byte-identical copies in two splits:
  `Train/img/sample_000131.png` repeats Test, and `Val/img/sample_000130.png`
  repeats Train. Those two copies are dropped.
- Expected output: 1,632 samples, 521,404,416 bytes.
- The index records `split`, `source_member` and `has_crack`, where
  `has_crack` means a CVM file exists for the image.

The 8-bit range image is the published native product. The card's field
table lists `image | Range image (8-bit PNG)`. The PNGs store one 8-bit
grayscale value per pixel, and the recipe writes those values unchanged. The
sensor's internal range data, which may have a higher bit depth, is not
distributed.

In the probed images the levels centre near 126 (mean about 126, mode 126),
with roughly 110-200 distinct levels. No millimetre scale is published, so
the values are ordinal relative-depth levels.

Not emitted:

- `anno/` crack masks (binary 0/255 labels)
- `CVM/` centerline GeoJSON
- `histograms/`
- `vis_cvm.py`

## Pipeline

1. **`download.sh`** fetches two files with curl: the pinned README (5,474 B)
   and the zip (238,011,522 B, resumable and stall-bounded). It enforces the
   zip's size, MD5 `62188344…` and SHA-256 `cf155a80…`. It then checks the zip
   structure: 4,536 entries, img counts of 1,139/245/250, CVM counts of
   870/185/197, and a valid IHDR on every image.
2. **`build.sh`** runs the self-test and then
   `scripts/crack_build.py build`. Members are read in sorted path order, so
   splits come in the order Test, Train, Val, then by stem. The build applies
   a strict PNG contract and fails on anything other than 512x624, bit depth
   8, colour type 0, non-interlaced. It removes duplicates by decoded-pixel
   SHA-256 and requires exactly the pinned pair. It also fails on degenerate
   images: constant, fewer than 16 distinct values, or a mode above 90 %.
   Output is the samples, `index/<id>/samples.jsonl` and
   `filtered/<id>/ingest_stats.json`.
3. **`verify.sh`** re-derives every sample with independent code
   (`scripts/crack_verify.py`):
   - a manual zip walk with CRC-32 checks
   - its own PNG walker and unfilter
   - a byte comparison of every sample
   - a recomputation of the index and statistics
   - a check of the duplicate list, the sample directory and the manifest
     counts
   - the aggregate SHA-256 pinned in `scripts/crack_pins.py`
     (`92e6ff31cb08540be9851df370c1028be656b8a4ac3055a4be96a1d749d91f24`,
     from the first real build on 2026-11-30)

`scripts/selftest.py` checks both decoders on synthetic data:

- 161 PNGs covering filter types 0-4, fixed and mixed per row
- split IDAT and ancillary chunks
- one full 512x624 image
- 15 malformed inputs that must be rejected
- a synthetic zip

## Realized output (build of 2026-11-30)

- 1,632 samples, 521,404,416 bytes: Test 250, Train 1,138, Val 244; 382
  crack-free images (no CVM file) included.
- Distinct levels per image: minimum 53, median 161. Largest modal fraction
  in any image 24.3 %. 673 images reach 0 and 85 reach 255; these extremes
  are kept as data.
- Build about 42 s, verify about 54 s (pure-stdlib Python).

## Notes and risks

- Range images are noisy and narrow-range, so the zlsim breadth gate may come
  out OK or WEAK. A single-sample probe put the nearest 8-bit family at
  distance 0.069 (an OOI ADV amplitude family).
- Rows (624) follow the PNG height and columns (512) the PNG width. The
  source does not state whether the image height is the driving direction.
