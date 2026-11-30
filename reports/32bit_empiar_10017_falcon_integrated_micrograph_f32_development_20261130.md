# EMPIAR-10017 Falcon II integrated micrograph float32 development

## Outcome

Accepted `empiar_10017_falcon_integrated_micrograph_f32`: 14 complete cryo-EM micrographs of E. coli beta-galactosidase from EMPIAR-10017. Each was recorded on an FEI Falcon II direct detector in integrating mode and deposited as MRC mode 2 (little-endian IEEE-754 float32). Each is the unaligned average of 24 movie frames (24 e/Å² in 1.5 s, 1.77 Å pixels).

This is the first 32-bit electron-microscopy image family in the local corpus. It is not a new modality: TEM and cryo-EM imaging already exist at 8 bits (`empiar_10511_k2_counting_movie_frames_u8`, sparse electron counts) and 16 bits (`zenodo_tem_tilt_series_i16`). What is new is the detector regime: dense, gain-normalized, frame-averaged integrating-mode intensities around 7e4 with fractional values. Measured zlsim breadth is OK. The nearest family is `downstream:h1_thrust` at distance 0.066 with 5.9% compression loss, and no EM family is among the nearest neighbours.

## Source and rights

- Entry: EMPIAR-10017, "Beta-galactosidase Falcon-II micrographs plus manually selected coordinates by Richard Henderson". DOI 10.6019/EMPIAR-10017, released 2014-11-19, status REL.
- Imageset: 84 single-frame MRC micrographs, 32 BIT FLOAT, 4096x4096, 1.77 Å.
- Host: `https://ftp.ebi.ac.uk/empiar/world_availability/10017/data/` (anonymous HTTPS).
- Licence: CC0-1.0. The EMPIAR FAQ states "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". `download.sh` re-fetches the FAQ and fails if the sentence disappears. The same archive-wide grant backs the accepted EMPIAR 10511, 10318, 10994 and 13192 recipes.
- Pins:
  - exact size of 67,109,888 bytes per file;
  - SHA-256 of the 1024-byte header and of a 64 KiB probe at row 2048, from `discover.sh`;
  - whole-file SHA-256 recorded from the first verified download and enforced by build and verify.

  EMPIAR publishes no checksums for this entry.

## Shape and conversion

- Natural record: one complete micrograph MRC file.
- Header: NX/NY/NZ = 4096/4096/1, MODE 2, NSYMBT 0, MAPC/R/S 1/2/3, stamp 0x44 0x41, blank labels.
- Conversion: the 67,108,864 bytes after the 1024-byte header are copied verbatim as one raw little-endian float32 sample of shape [4096, 4096], row-major, x fastest. No byte swap, scaling, cropping or tiling.
- Selection: listing indices 3, 9, …, 81, the bin centres of 14 equal bins over the 84 name-sorted micrographs. They span both acquisition sessions (2012-06-12 15:14 to 2012-06-13 10:16). 14 whole files is the largest count under the 1 GB primary cap.
- Edge fill from the original processing is kept as deposited. Its layout is identical in all 14 frames:
  - rows 0–96 and 4009–4095 are replicated (182 duplicate rows);
  - every row has a constant 69-pixel leading run and a 108-pixel trailing run.

  About 8.5% of pixels repeat a neighbour. The modal value is the top-block pad value, at 0.063% of pixels. These quantities are recorded per sample in the index.

## Accepted output

- Primary samples: 14
- Primary values: 234,881,024 (16,777,216 per sample)
- Primary bytes: 939,524,096
- Pinned micrograph download: 939,538,432 bytes (939,644,065 including the entry JSON, FAQ and listing)
- Global range: 2,048.604 to 95,184.79. Per-sample min and max equal the header DMIN and DMAX.
- Per-sample mean: 66,291–76,296, median 69,115. Standard deviation: 2,224–3,296.
- Distinct low-24-bit patterns per frame: 1.61M–2.26M
- Maximum modal fraction: 0.00063. Maximum equal-left fraction: 0.0427.
- zlib level-1 ratio: 0.734–0.742
- Output digest: `70afb2bdb2f01859aa60d2674baa1f530e7fdabdb2c43177a488ca7f24c4e7bb`

## Judge checks

**Gate and verify**
- `python3 tools/autocollect/gate.py staging/empiar_10017_falcon_integrated_micrograph_f32` passed with no warnings.
- I ran `bash staging/…/verify.sh` myself: exit 0 in about 140 s. All 14 samples were byte-compared with source[1024:]. Index rows, ingest statistics and manifest totals were re-derived.
- `sha256sum` of two source files (slots 4 and 13) matches the pinned `file_sha256`.

**Recipe scripts**
- `build.sh` reads only `.data/downloads`.
- `download.sh` is curl-only, resumable and stall-bounded, and validates each file before renaming it.
- There are no credentials in any script.

**Licence**
- I read the CC0 sentence in the downloaded FAQ HTML.
- The entry JSON confirms MRC, 32 BIT FLOAT, 4096x4096, 84 images, 1.77 Å, and the 24-frame-average description.

**Bytes** (stdlib inspection of slots 0, 5, 9 and 13)
- Byte lanes:
  - lane 3 is a constant 0x47 and lane 2 has 74–137 values, as expected for positive floats in 2^15–2^17;
  - lanes 0–1 are near-uniform.
- Width:
  - 87–100% of interior values sit on the 1/128 grid, which is simply the float32 ULP above 65,536;
  - so the full mantissa is used, there is no integer lattice, and the float32 width is honest.
- Defects: 1–2 pixels per frame are below 40,000 (the DMIN defect pixels); none are above 110,000.
- Spatial structure:
  - interior neighbour correlation is 0.50–0.78, consistent with charge spread in an integrating detector;
  - 256-pixel block means vary with sd 400–1,300 (ice and illumination structure).

**Cross-sample similarity**
- Raw interior correlation between frames has median 0.02 and maximum 0.36. All payloads are unique.
- High-pass analysis found a shared detector fixed pattern in the six session-1 frames:
  - pairwise high-pass correlation 0.65–0.73;
  - high-pass sd about 2,000, against about 1,100 in session 2, where the correlation is about ±0.1.
- This is gain non-uniformity in the deposited data, not duplication: low-frequency content and shot noise differ, and unit and scale are unchanged. It is noted here as a diversity limit, not a defect.

**Novelty**
- `novelty.py` matches EMPIAR only at the host/path level and finds no hit for 10017, Falcon or micrograph at 32 bits, locally or downstream. A cryo-ET f32 tomogram in staging is reconstructed-volume material and not yet accepted.
- Labelled `new_content_same_modality`. The breadth keys are mapped to the existing vocabulary: `tem_image`, `cryo_em_detector`, `ftp.ebi.ac.uk/empiar`.

**Volume**
- 14 samples is cap-limited: 84 records of 67 MB exist and tiling is forbidden.
- The extraction ratio is about 1.0.

**Cosmetic nits** (not blocking)
- Stale threshold comments in `falcon_micrographs.py` (MAX_DUPLICATE_ROWS, MAX_MODAL_FRACTION).
- A ",," typo in the manifest's `semantic_meaning`.
- An empty `EXPECTED_OUTPUT_DIGEST`.
