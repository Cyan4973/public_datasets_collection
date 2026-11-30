# NIST AM Bench 2022 Ti-6Al-4V high-speed X-ray keyhole frames uint16 development

## Outcome

Accepted `nist_ambench2022_ti64_photron_keyhole_xray_frames_u16` from NIST Public Data Repository record mds2-2525, *Asynchronous AM Bench 2022 Challenge Data: Real-time, simultaneous absorptance and high-speed X-ray imaging*, RMM version 1.3.2, doi:10.18434/mds2-2525.

Each sample is one raw camera frame from the Photron FASTCAM SA-Z. At the APS 32-ID-B beamline that camera images the scintillator of the high-speed X-ray transmission setup, recording laser spot and scan melting of 300 µm Ti-6Al-4V (SRM 654b) plates at 50,000 fps with a 2.5 µs exposure.

This is new content in a known modality: 16-bit X-ray transmission images already exist locally (`tcia_cmmd_mammography_u16`, `tcia_covid19_ny_sbu_chest_cr_u16`, `tcia_ldct_siemens_ct_projections_u16`). What it adds is synchrotron melt-pool and keyhole dynamics recorded as raw 12-bit, MSB-aligned scintillator-camera DN.

It took one repair cycle. The first build used a frame-median ≥ 4096 beam-on rule, which admitted three frames that the closing X-ray shutter had partly blanked. The repaired rule keeps a frame only if its lower 1st percentile is ≥ 4096.

## Source and rights

- Source: the two raw image zips of mds2-2525 (the record has no others; the processed, captioned and wAbsorption zips, the AVIs and the CSVs are not used):
  - `Scan on Bare Metal_XrayImages_Raw.zip`: 210,482,529 B, sha256 `734870226b6fa5ec30e93becd3d8c7c032c3fbc36e39aed16a7b99841aa779ae`
  - `Spot on Bare Metal_XrayImages_Raw.zip`: 178,878,695 B, sha256 `9b2bf101742fb2bfd175a2e237da3b10ae4de512c3daa983133aae36eda949e3`
  - Record README v2.0.0 (provenance only): 21,907 B, sha256 pinned. It names APS 32-ID-B, 50,000 fps and 2.5 µs exposure.
- License: the RMM record declares `https://www.nist.gov/open/license` and `accessLevel` public. That page states that, under 17 U.S.C. 105, works of NIST employees are not subject to copyright in the United States, and it grants a royalty-free worldwide right to print, publish, distribute and create derivative works, with attribution to NIST. `download.sh` re-checks the license, access level and the pinned size, sha256 and downloadURL of each component against the live record on every run.
- No personal data: the frames are laboratory X-ray images of metal samples.

## Shape and conversion

- Natural record: one camera frame, i.e. one uncompressed little-endian 16-bit TIFF in the zip.
  - Scan run: 1024x400, 451 frames, with a Photron `.cih` header (FASTCAM SA-Z 2100K, 50000 fps, shutter 1/400000 s, EffectiveBit Depth 12 on the high side, Pre-LUT DEF1, gain 1.0, gamma 1.00).
  - Spot run: 640x600, 451 frames, no `.cih`.
- Decode: zip central directory, then raw-deflate inflate with CRC check, then TIFF IFD validation (BitsPerSample 16, Compression 1, 100 contiguous strips), then the 2·W·H strip bytes written unchanged as row-major uint16.
  - Values keep the native 12-bit MSB alignment (every value a multiple of 16). They are not shifted, dark-corrected or flat-fielded.
- Selection:
  - Each run ends with the X-ray shutter closing, which blanks the top and bottom bands of the field first.
  - A frame is kept only if p1 = `sorted(values)[(n-1)//100]` ≥ 4096. Steady frames have p1 6176-7216; every fading or dark frame has p1 ≤ 1520.
  - The kept frames must be a contiguous prefix starting at frame 1 (fatal otherwise).
  - From that prefix, frame numbers 1, 4, 7, ... are kept (stride 3, 60 µs apart) to avoid 20 µs near-duplicates.
- Homogeneity: both runs share one camera, beamline, exposure, material, session and value lattice, and one DN scale (beam-on medians 8864-9824, p1 6176-7216). Only the ROI geometry, recorded per sample, and the laser motion differ.

## Accepted output

| run | full-field frames | excluded (fade + dark) | emitted | bytes |
|---|---|---|---|---|
| scan (1024x400) | 1..419 | 420-451 (32) | 140 | 114,688,000 |
| spot (640x600) | 1..416 | 417-451 (35) | 139 | 106,752,000 |
| total | 835 | 67 | **279** | **221,440,000** |

- Primary series: `xray_frame_dn_u16` (uint16, little-endian)
- Primary values: 110,720,000
- Sample size: 409,600 values (scan) / 384,000 values (spot); median 409,600
- Value range: 1600..65520, global bitwise OR 0xFFF0
- 101 frames contain saturated pixels (65520); the largest share in any frame is 0.012%
- Max single-value fraction in any frame: 0.0092
- Download: 389,361,224 pinned bytes (plus the 21,907 B README)
- Aggregate SHA-256 of the samples concatenated in index order: `be9742074a6984e2bb65e3211ba3a5ad614a610dbd1556d80064193c606856c0`
- zlsim: OK, nearest `silicon_ebsd_detector_u16` at 0.1113 (compression loss 0.0278, so the feature distance separates them). The README still quotes 0.109 from the pre-repair build.

## Judge checks

- `gate.py`: PASS, no warnings (279 samples, 221,440,000 bytes, median 409,600 values, width 16).
- `verify.sh`, run by me: passed (scan 419/32/140, spot 416/35/139). `scripts/selftest.py`, run in `/tmp` scratch: passed, including the synthetic partly blanked frame whose median is ≥ 4096 but p1 < 4096.
- Independent decode: I decoded all 902 frames with stdlib `zipfile` and TIFF tag 273, independently of both recipe parsers.
  - All 279 emitted samples match byte for byte.
  - p1 ≥ 4096 gives exactly scan 1..419 and spot 1..416. p1 falls 6688 → 1120 at scan f420 and 6400 → 1520 at spot f417.
  - Emitted frames contain no row with mean < 3000 DN (lowest row mean 6266) and no pixel < 2048.
  - The three frames the old rule admitted (scan 421, spot 418, spot 421: 15.3%, 9.4% and 47.1% dark pixels) are no longer emitted.
- Byte character:
  - Order-0 entropy is 8.6-9.4 bits per value; zlib ratio 0.49-0.56, xz 0.43-0.49.
  - Stride-3 neighbours differ by 12-24 codes MAD, and drift from frame 1 grows to 22-27% of pixels changing by more than 64 codes over a run. These are not near-duplicates, and all sha256 values are unique.
- Rights: I read the local RMM record (license, accessLevel, publisher NIST, all 28 components) and fetched the NIST open license page myself.
- Scripts: build.sh and verify.sh make no network calls, and no script contains credentials.
- Novelty: `novelty.py` finds no use of mds2-2525 anywhere (the other NIST matches are mds2-2767, mds2-2309 and mds2-4306), and `--type/--instrument/--archive` each return 0. The vocabulary shows existing 16-bit X-ray transmission families, hence `new_content_same_modality`.
- Caveat: only two acquisitions, so frames within a run are strongly correlated. That is the full raw-frame scope of the record.
