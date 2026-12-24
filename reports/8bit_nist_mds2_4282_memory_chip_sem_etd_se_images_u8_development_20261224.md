# NIST mds2-4282 memory-chip SEM ETD secondary-electron images uint8 development

## Outcome

`nist_mds2_4282_memory_chip_sem_etd_se_images_u8` is accepted. Each sample is one complete secondary-electron SEM image frame from the NIST CHIPS-metrology record "Multi-Resolution Spatially Sparse Image Collection of Memory Chip" (mds2-4282 v1.0.0, DOI 10.18434/mds2-4282).

The family is distinct from the accepted SEM family `empiar_13192_sbfsem_vessel_slices_u8`:

| | this family | empiar_13192 |
|---|---|---|
| contrast | Everhart-Thornley secondary-electron topographic contrast | backscattered-electron contrast |
| specimen | patterned non-volatile memory die | resin-embedded tissue (serial block-face) |
| measured best_bf | 1.528 | 1.227 |

## Source and rights

- **Source:** NIST Public Data Repository, ark:/88434/mds2-4282, version 1.0.0 (RMM record modified 2026-08-03).
- **Contents:** 62 FEI TIFFs in four folders, sample 1 to sample 4 (19 / 17 / 13 / 13; sample 2 has no 008). Each TIFF is 11,611,968-11,611,996 B, 719,942,908 B in all. Each has a NexusLIMS `.tif.json` and a `.sha256` companion.
- **Pinning:** every file's size and sha256 is pinned in `scripts/files.tsv`, and each published companion must equal the pin. The 4,888 B `4282_README.txt` is sha256-pinned.
- **License:** the RMM record gives `license = https://www.nist.gov/open/license` and `accessLevel` public, and all five authors are NIST staff.
  - The license page says: "Data/works created by NIST employees that are not covered by the Standard Reference Data Act are subject to 17 U.S.C. §105 and generally are not subject to copyright protection within the United States." It asks for attribution and has no research-only or non-commercial clause.
  - The README says: "This data is publicly available according to the NIST statements of copyright, fair use and licensing."
  - This is the same basis as the accepted `nist_mds2_4283_aztec_ebsd_detected_band_count_u8` and `nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8`.
- **Personal data:** the operator name is redacted upstream (`XXXXXXXX`).

## Shape and conversion

Each TIFF was written by FEI xT 4.1 on a Quanta 200 FEG ESEM, a single-beam instrument with an XL30SB chamber:

- classic little-endian TIFF with one IFD;
- 2048 x 1887 pixels, RGB 8,8,8 chunky, uncompressed;
- one row per strip, 6144 B per strip;
- FEI INI block in tag 34682.

Rows 0..1767 (INI ResolutionY) are the scanned image. Rows 1768..1886 are the 119-row databar (`DatabarHeight=119`), which is not emitted.

The grey detector signal is replicated into R, G and B. The sample is the R byte of each pixel, which keeps one of the identical components and applies no rescaling. The output is raw uint8, row-major [1768, 2048], 3,620,864 values per sample.

Fixed on every frame, asserted from the INI and cross-checked against the JSON:

| parameter | value |
|---|---|
| detector | ETD (Mix 100, grid +250 V) |
| beam | 30 kV, spot 3, 10 us dwell, single frame |
| analog detector setting | contrast 65.8973, brightness 43.0319 |
| digital processing | contrast 1, brightness 0, gamma 1, PostProcessing None |
| vacuum | high vacuum |

Varying from frame to frame:

- pixel size, 0.565 nm to 3.418 um;
- stage X/Y;
- working distance, 9.87-10.11 mm;
- scan rotation.

xT burned-in overlays are kept as stored:

- **56 frames:** a 1-px green outline. In R, rows 0, 1 and 1767 and columns 0, 1 and 2047 read 0 (0.3159% of values). The README and manifest list only columns 0 and 2047; column 1 also reads 0 (black inner line). This is a documentation nit only.
- **6 frames:** a 16-px left-edge marker instead of the outline.

## Accepted output

- Primary series: `etd_se_grey_r_u8` (uint8, little-endian, `native_numeric`)
- Samples: 62, one per TIFF (the whole record)
- Values per sample: 3,620,864 (min = median = max)
- Primary values: 224,493,568
- Primary bytes: 224,493,568
- Download: 720,345,390 B on disk (62 TIFFs, 62 JSONs, 62 companions, README)
- Per-frame R==G==B fraction: 0.997893-0.999996
- Distinct values per frame: 157-234
- Modal share: at most 0.138
- Aggregate SHA-256 of the samples concatenated in index order: `06a4fb9773500e2b00640977a8d869fb9ca176930fae41feb6cc1fd7314aed98`
- Strict v2: OK
  - own best_bf 1.528 (top op `zl.range_pack`), gap_pct -0.39
  - nearest family `empiar_13192_sbfsem_vessel_slices_u8`: fdist 0.1432, d_bf 0.2197, c_top3 0.114 (not a clone)
  - no redundant-series, sibling-clone, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** `verify.sh`, re-run by the judge, passes (62 samples, 224,493,568 B).
- **Build:** `build.sh`, `build.py` and `selftest.py` contain no network I/O.
- **Raw TIFF rows** (3/004 and 4/001), read with `struct`:
  - Rows 0 and 1767 and column 0 are pure green (0,255,0); row 1 and column 1 are black.
  - Row 1768 is the white top of the databar, so the crop is exact.
  - 3/004 has 0 non-grey interior pixels out of 3,609,425. 4/001 has 14, all from the yellow marker.
- **Value distributions:**
  - The detector signal floor is about 22-73. The zeros come only from the overlay.
  - 255 clipping is at most 0.6%.
  - Mid-row compression is zlib 1.11-1.29x and xz 1.26-1.58x.
- **Spatial lag-1 correlation**, computed on all 62 frames, is 0.66-0.99. The highest-zoom frame, 2/018 at 0.565 nm, gives 0.905, so these frames are oversampled structure, not white noise.
- **Near-duplicates:**
  - Same-pixel-size overviews (1/001-005, 4/001-002, 4/013) correlate 0.63-0.89 but are separate acquisitions at stage offsets of 0.7-10 mm.
  - The six frames at 24 nm (1/009-014) correlate -0.03 to 0.32.
  - 3/006 and 3/007 share a stage position but differ in scan rotation (270 vs 306.5 deg) and correlate 0.18.
  - All 62 payload hashes are distinct.
- **Rights:** the judge fetched the RMM record (license URL, public access, NIST authors) and the NIST license page, and read the pinned README text.
- **Novelty:**
  - The novelty.py term search, plus the type, instrument and archive searches, finds no SE-SEM or IC-SEM family locally or downstream. The only downstream 8-bit SEM is `carotid2_sbfsem_bse_u8`.
  - The `--url` mode crashed with a urlparse ValueError (tool issue), so the term and host checks were used instead.
  - Labelled `new_content_same_modality` rather than the card's `new_modality`, because 8-bit SEM grey imaging already exists as BSE.
- **Reservations, none blocking:**
  - The 62 frames come from 4 chip fragments on one day.
  - The low-magnification overviews of a fragment overlap spatially.
  - The overlay border is kept in R as stored.
