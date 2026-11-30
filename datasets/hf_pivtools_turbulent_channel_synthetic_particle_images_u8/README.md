# PIVtools Turbulent Channel: synthetic planar PIV particle images (Case A clean), uint8

Raw 8-bit camera frames of synthetic **particle image velocimetry (PIV)**
recordings from the reproducibility capsule of the PIVtools software paper.
Each frame shows about 85,000 Gaussian tracer particles of ~3 px diameter in a
1.2 mm laser sheet, imaged on a 2048x2048 planar camera with no sensor noise.
Particle positions come from the Johns Hopkins Turbulence Database (JHTDB)
turbulent channel-flow DNS (Re_tau ~1000). The images were rendered with the
EUROPIV Synthetic Image Generator.

- Source: <https://huggingface.co/datasets/MTT69/TurbulentChannel>, git revision
  `02ce80485cf859692126cc5f90fdc5b727608951` (ungated, anonymous)
- Scope: `planar_clean/B00001_A.tif` .. `B00050_B.tif`, 50 pairs = 100 frames
  in pair order (the source has 4,000 pairs, 33.6 GB)
- Output: 100 samples of 4,194,304 uint8 values = 419,430,400 bytes
- Download: 102 files, 419,473,246 bytes (100 TIFFs of 4,194,560 bytes, plus
  LICENSE and the dataset card)

## Credit and license

CC BY 4.0. The repository `LICENSE` (pinned) reads:

> Creative Commons Attribution 4.0 International (CC BY 4.0)
> Copyright (c) 2026 Morgan T. Taylor, J. M. Lawson, B. Ganapathisubramani,
> University of Southampton ... Adapt — remix, transform, and build upon the
> material for any purpose, even commercially.

The card YAML says `license: cc-by-4.0`. The card's License section says the
JHTDB-derived content "is redistributed here under the same permissive terms".

Please cite:

- Taylor, M.T., Lawson, J.M. & Ganapathisubramani, B. (2026). *PIVtools: A
  comprehensive open source software for particle image velocimetry.*
  SoftwareX 35, 102967. doi:10.1016/j.softx.2026.102967
- Johns Hopkins Turbulence Database, channel flow DNS,
  <http://turbulence.pha.jhu.edu> (source of the particle trajectories). See
  the JHTDB usage policy for its citation requirements.

Change made here: the TIFF wrapper is removed and the raster is kept unchanged.

## Material and homogeneity

One case (Case A: clean, planar), one renderer, one camera geometry, one
particle density, one bit depth. Frames A and B of a pair are two exposures
separated by the PIV inter-frame time, so B is a displaced copy of A's
particle pattern. Both come from the same generation process.

Excluded on purpose, because they are different regimes:

| Folder | Why excluded |
|---|---|
| `planar_noisy/` | Case B: 22k particles plus Gaussian noise (mean 80, std 16). The value distribution is entirely different (H0 ~6.2 bits, mean ~81). |
| `stereo_clean/`, `stereo_noisy/` | 1440x2080, ±45° Scheimpflug geometry |
| `experimental/cam4_normalised/` | real camera, 16-bit, 512x1836. A possible separate 16-bit candidate. |
| `calibration/`, `planar_clean/mask_Cam1.mat` | ChArUco boards and a mask, not flow frames |

## Value statistics and the dominant zero

Measured on 1 MiB range probes (rows 0–511 of B00001_A, rows 1536–2047 of
B00001_B):

| | B00001_A top | B00001_B bottom |
|---|---|---|
| exact zeros | 71.1% | 71.7% |
| distinct values | 249 | 250 |
| max | 255 | 255 |
| mean | 7.84 | 7.67 |
| order-0 entropy | 2.55 bits | 2.51 bits |
| horizontal delta entropy | 3.20 bits | 3.15 bits |
| per-row zero fraction | 0.65–0.76 | 0.66–0.77 |

Full realized output (100 frames, 419,430,400 values, from the build's
`ingest_stats.json`): zero fraction 0.7138 (per frame 0.712–0.716),
value-255 fraction 1.7e-5, order-0 entropy 2.53 bits, horizontal-delta
entropy 3.17 bits, delta-zero fraction 0.659. Every frame has 253–256
distinct values, max 255, mean 7.69–7.80.

About 71% of the values are exactly 0. **This is genuine unlit background,
not fill or no-data.** Case A is rendered without sensor noise, so every
pixel outside a particle image and its Gaussian tail gets no light. The
remaining ~29% are smooth 3-px Gaussian blobs with a continuous range of
peak brightness up to 255 (particles at different depths in the
Gaussian-profile laser sheet). The zero fraction is uniform across rows.
There is no masked region and no border.

Similarity to other u8 families: the material is sparse like the 8-bit
electron-counting frames (e.g. EMPIAR K2 counting u8). Those frames are
Poisson counts of 0–3 with isolated single-pixel events, though, while these
frames have spatially correlated multi-pixel peaks and ~250 distinct levels.
They also differ from binary bitmaps (MNIST, QuickDraw) and from dense natural
or microscopy rasters. `zlsim.py gate` decides this on the bytes after build;
this README makes no claim beyond the statistics above.
`filtered/<id>/ingest_stats.json` records the full-output histogram, order-0
entropy and horizontal-delta entropy.

Synthetic origin: these frames are a published upstream simulation rendering,
produced and distributed by the dataset authors as a PIV benchmark. Protocol
rule 2 allows published simulation outputs. The values are not a local
numericization.

## Decode

Each frame was checked by range GET on B00001_A and B00050_B. It is a
little-endian classic TIFF (`II*\0`) with one IFD at offset 8 and 14 tags:
ImageWidth=ImageLength=2048, BitsPerSample=8, Compression=1,
Photometric=1 (min-is-black), StripOffsets=256, SamplesPerPixel=1,
RowsPerStrip=2048, StripByteCounts=4194304, plus resolution, an
ImageDescription `{"shape": [2048, 2048]}` and Software `tifffile.py`. The
next-IFD pointer is 0. `scripts/piv_frames.py` parses the IFD with `struct`,
asserts all of this (any unknown tag, extra IFD, extra strip, other
compression or depth fails), and slices the single strip. No decompression
or reordering is needed. The parser self-test (`selftest`, run by `build.sh`)
covers a valid synthetic TIFF and nine malformed variants.

## Scripts

- `discover.sh`: documents how `pins.tsv` was resolved (HF `paths-info` API at
  the pinned revision gives the LFS size and sha256 per frame). Not part of
  the download path.
- `download.sh`: one-byte liveness check, then resumable `curl -fL -C -`
  with retries and stall detection (`--speed-limit 1024 --speed-time 120`,
  no `--max-time`) into `.part` files. Each file must match its pinned size
  and sha256. TIFFs must also pass the strict parser and the degeneracy
  bounds, LICENSE must contain the CC BY 4.0 title, the authors and the JHTDB
  line, and the card must contain the license and spec lines. Existing
  validated files are reused.
- `build.sh`: local only. Runs the parser self-test, re-checks the sha256 of
  every file, decodes, and writes
  `samples/<id>/planar_clean_particle_image_u8/<pair>_<frame>.u8` with per-frame
  index rows (shape, source path and sha256, sample sha256, min, max, mean,
  zero fraction, distinct count) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-reads every TIFF, re-derives the strip via a second IFD
  walk cross-checked against the strict parser, byte-compares every sample,
  re-checks the index fields and per-frame statistics, and rejects degenerate
  frames: constant, zero fraction outside [0.40, 0.95], fewer than 128
  distinct values, max < 200, or mean outside [2, 40]. It also rejects
  duplicate rasters and stray files, and checks the manifest `sample_count`
  and `total_size_bytes`.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/hf_pivtools_turbulent_channel_synthetic_particle_images_u8/`.
