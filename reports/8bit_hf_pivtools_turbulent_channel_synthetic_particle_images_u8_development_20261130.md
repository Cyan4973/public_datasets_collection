# PIVtools turbulent-channel synthetic PIV particle images uint8 development

## Outcome

Accepted `hf_pivtools_turbulent_channel_synthetic_particle_images_u8` from the official PIVtools TurbulentChannel validation dataset on Hugging Face, pinned at git revision `02ce80485cf859692126cc5f90fdc5b727608951`.

This is the corpus's first family of raw particle-image-velocimetry camera frames. The only PIV-related recipe so far, `zenodo_morphodunes_piv_f64`, holds derived velocity-vector fields. This recipe keeps the scattered-light intensity rasters that PIV cross-correlation operates on. The rasters are sparse ~3 px Gaussian tracer-particle images on an exact-zero, noise-free background.

## Source and rights

- Source: `https://huggingface.co/datasets/MTT69/TurbulentChannel`, folder `planar_clean/` (Case A: 85,000 particles per image, ~3 px diameter, 1.2 mm laser sheet, no sensor noise, JHTDB channel flow at Re_tau ≈ 1000, rendered with the EUROPIV Synthetic Image Generator)
- Pinned files: 100 TIFFs of 4,194,560 bytes each, plus LICENSE (1,362 B) and the dataset card (15,884 B). Per-file size and sha256 are in `pins.tsv`; the LFS sha256 values were resolved through the HF paths-info API (see `discover.sh`).
- Download: 102 files, 419,473,246 bytes
- License: CC BY 4.0. The pinned LICENSE names Taylor, Lawson and Ganapathisubramani (University of Southampton) and grants Share and Adapt for any purpose, including commercially. The card YAML declares `license: cc-by-4.0`. The card says JHTDB-derived content is redistributed under the same terms.
- Attribution: PIVtools paper (SoftwareX 35, 102967, doi:10.1016/j.softx.2026.102967) and JHTDB credit, recorded in the manifest and README.

## Shape and conversion

Each natural record is one PIV camera frame, frame A or B of image pair `B0000N`. Each frame is a little-endian baseline TIFF: one IFD, 2048x2048, BitsPerSample 8, uncompressed, min-is-black, one strip of 4,194,304 bytes at offset 256.

`scripts/piv_frames.py` parses the IFD with `struct` and rejects any unknown tag, extra IFD, extra strip, other compression or other depth. It then writes the strip unchanged as a row-major 2048x2048 uint8 sample. The TIFF header, IFD and tag values are not kept.

Scope is the first 50 of 4,000 pairs, in pair order. Consecutive pairs are independent snapshots. Within a pair, B is a displaced copy of A, which is the native PIV acquisition unit. Excluded on purpose: planar_noisy (Case B, Gaussian noise of mean 80 / std 16), the stereo geometries (1440x2080), experimental 16-bit cam4 frames, calibration boards and the mask file.

## Accepted output

- Primary samples: 100 (B00001_A … B00050_B)
- Values per sample: 4,194,304 (2048 × 2048)
- Primary values and bytes: 419,430,400
- Zero fraction: 0.7138 overall, 0.712–0.716 per frame (genuine unlit background in the noise-free Case A)
- Distinct values per frame: 253–256; max 255 in every frame; value-255 fraction 1.7e-5
- Mean per frame: 7.69–7.80
- Order-0 entropy: 2.53 bits; horizontal-delta entropy: 3.17 bits; delta-zero fraction 0.659
- zlsim breadth: OK, nearest `downstream:quickdraw_bitmap_u8` at 0.0912

## Judge checks

- `gate.py`: PASS, no warnings. 100 samples, 419,430,400 values, median 4,194,304, width 8.
- `verify.sh` (run by the judge): every frame byte-identical to the raster re-derived from the pinned TIFFs through an independent IFD walk. Index fields, degeneracy bounds, duplicate checks and manifest totals pass.
- build.sh, verify.sh and the tool contain no network calls. No credential patterns in any script.
- Bytes: five frames inspected directly.
  - Row-band zero fractions are uniform (0.708–0.719), with no borders or masks.
  - Pixel windows show smooth 3 px Gaussian blobs.
  - The full-output histogram is smooth with no combing. A knee at 125 marks single-particle peak intensity; higher values come from particle overlaps, and 255 is clipping.
- Cross-frame structure:
  - A→B best normalized cross-correlation is 0.81–0.93 at dx = +11..+15 px, dy ≈ 0, a channel-flow displacement profile across rows.
  - B(n)→A(n+1) is ≤ 0.16 at any shift within ±30 px, so pairs are independent snapshots, not a time-resolved chain.
- Rights: the judge read the downloaded LICENSE and card text directly.
- Novelty:
  - `novelty.py --url/--terms` found no PIV particle imagery at any width, locally or downstream.
  - `--type/--instrument/--archive` each returned 0 matches.
  - The label was lowered from the scout's `new_modality` to `new_content_same_modality`, because 8-bit camera intensity rasters already exist in the corpus.
- Synthetic origin: the frames are an upstream published simulation rendering, consistent with accepted precedents such as PDEBench, The Well and Procgen CoinRun. They are not a local numericization.
- Minor note: the LICENSE cites the paper as "SoftwareX (submitted)", while the card gives the published SoftwareX 35, 102967 reference. The recipe uses the published reference.
