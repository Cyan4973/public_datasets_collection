# IRRMC CSGID X-ray diffraction frames, APS 19-ID ADSC Quantum 315r SN 914 (uint16)

The recipe collects 40 raw rotation-method X-ray diffraction images of protein crystals, one frame per
structure-determination project. Each frame is the native 3072x3072 `unsigned_short` raster of an ADSC
SMV `.img` file. The sources are the Center for Structural Genomics of Infectious Diseases (CSGID)
project archives on the Integrated Resource for Reproducibility in Macromolecular Crystallography
(IRRMC, <https://proteindiffraction.org/>).

## Source and licence

- Portal: IRRMC, University of Virginia. Raw images behind PDB depositions of the structural-genomics
  centres. Project tarballs live at `https://data.proteindiffraction.org/csgid/<project>.tar.bz2`
  (0.5-5 GB each). They are served anonymously with `Accept-Ranges: bytes`.
- Licence: the IRRMC home page says *"Data downloaded from IRRMC may be freely used under the Creative
  Commons license CC0 ( Public Domain Dedication Waiver)."* `download.sh` fetches the page and fails
  if the sentence is gone. Citing IRRMC and the dataset DOIs is requested, not required. The DOIs
  are pinned in `scripts/projects.tsv` and copied into the index.

## What is collected

| | |
|---|---|
| Detector | ADSC Quantum 315r, serial 914, 3x3 TH7899 CCD modules, 2x2 **hardware** binning, 102.588 um pixel |
| Beamline | APS Structural Biology Center 19-ID (`BEAMLINE_NAME=ID19_`) |
| Frames | 40, one per project (40 different crystals), collected 2008-2012 |
| Geometry | 3072 x 3072 uint16, slow axis first, little-endian |
| Exposure | 1-10 s, 0.5-1.0 degree oscillation, 0.977-0.980 A, 162-420 mm distance |
| Output | 40 x 18,874,368 B = 754,974,720 B (377,487,360 values) |
| Download | 6, 7 or 8 MiB bzip2 prefix per project (15 / 23 / 2 projects), 279,969,792 B in total, out of 60.2 GB of archives |

**Homogeneity.** The recipe pins one detector regime, checked on every frame header:
`HEADER_BYTES=6144`, `DIM=2`, `TYPE=unsigned_short`, `SIZE1=SIZE2=3072`, `BIN=2x2`, `BIN_TYPE=HW`
(twice), `PIXEL_SIZE=0.102588`, `DETECTOR_SN=914`, `CCD=TH7899`, `CREV=1`, `ADC=fast`, `UNIF_PED=1500`,
`IMAGE_PEDESTAL=40`, `BEAMLINE_NAME=ID19_`. The probes also found other variants, all excluded:
- serial 458 (a second Q315 seen in 19-ID CSGID data, some with 6656-byte headers)
- software-binned frames (`BIN_TYPE=SW`, 13 of the probed SN 914 projects)
- `CREV=0` frames from 2008
- unbinned 6144x6144 frames
- Pilatus CBF projects

**Pixel content.** Values are CCD counts with a 40 ADU pedestal. The background sits roughly 50 to a
few hundred ADU above zero. Bragg spots, solvent and ice rings sit on top of it, and so does the
beam-stop shadow. Strong reflections **saturate at 65535**. Those pixels are kept as they are, and
build.sh records the count per frame (`saturated_65535`). Zero pixels occur, mostly at the detector
margins. They are kept. Nothing is pedestal-subtracted, masked, cropped or rescaled.

## Byte order: settled empirically

Every header carries `BYTE_ORDER` twice, and the two contradict each other:
`BYTE_ORDER=big_endian;` comes early and `BYTE_ORDER=little_endian;` a few lines later. The decoded
probe rows (the first ~147 detector rows of a frame, from the 448 KB discovery prefix) settle it:

| Project (probe rows) | LE p1 / median / p99 | LE neighbour abs-diff | BE median | BE neighbour abs-diff |
|---|---|---|---|---|
| IDP01304_4it5 | 0 / 149 / 192 | 6 | 38144 | 1447 |
| IDP00038_3sr3 | 0 / 144 / 211 | 6 | 36864 | 1477 |
| IDP00044_3e4f | 0 / 108 / 150 | 7 | 27648 | 1730 |
| IDP00038_3u1b | 0 / 626 / 907 | 12 | 24065 | 5964 |

Read little-endian, the background sits just above the 40 ADU pedestal and is spatially smooth.
Read big-endian, it spreads into the tens of thousands with neighbour differences of about 1,500,
which is what byte-swapped noise looks like. The second key (`little_endian`) is correct, and the
pixel block is copied without a swap. build.sh and verify.sh recompute this evidence on every 8th
row of each full frame:
- the median of the LE reading and of the byte-swapped reading
- the mean absolute horizontal neighbour difference of each reading

A frame is rejected if the LE reading is not at least 10x smoother. The values are stored in
`filtered/<id>/ingest_stats.json`.

## Selection (discover.sh, scripts/discover_pins.py)

1. On the IRRMC search `beamline=19-ID` (100 per page, 7 pages, 608 projects on 2026-11-30), collect
   the 385 `csgid/*.tar.bz2` links and byte-sort them.
2. Probe every third link (129) with one 458,752-byte range. That is enough to decode the first
   bzip2 block: tar headers plus the SMV header of the first `.img` member.
3. Keep the projects whose first `.img` member is 18,880,512 bytes and whose header matches the
   regime exactly: 56 projects.
4. Take 40 of them at evenly spaced positions `floor((2k+1)*56/80)`.

40 frames (755 MB) stay well under the 1 GB cap. The full population of matching projects is roughly
3x56. Adding more would bring more crystals of the same regime, not new material.

`scripts/projects.tsv` pins the following for each project:
- URL, archive size, Last-Modified and ETag
- DOI
- first `.img` member name and size, and header size
- SMV DATE, DISTANCE, OSC_RANGE, TIME and WAVELENGTH

The columns `prefix_bytes`, `prefix_sha256` and `frame_sha256` were filled in from
`filtered/<id>/realized_pins.tsv` after the first download (2026-11-29), and download.sh, build.sh and
verify.sh now enforce them. A changed archive therefore fails loudly instead of silently changing a
sample.

## Bounded download

`download.sh` never fetches whole archives. For each project it requests ranges from byte 0, growing
the prefix from 6 MiB in 1 MiB steps up to a 24 MiB cap. It stops as soon as the first `.img` tar
member decodes completely. The final length therefore depends only on the archive bytes, not on how
the transfer was interrupted. Realized: 15 prefixes stopped at 6 MiB, 23 at 7 MiB and 2 at 8 MiB
(about 2.5-3:1 bzip2 on the first frame plus tar/header overhead).

Each chunk must be an exact `206` with the expected `Content-Range` total, which is the pinned
archive size. Partial chunks are kept and resumed. Transfers are stall-bounded
(`--speed-limit 1024 --speed-time 120`) and have no `--max-time`. If the member is not complete at
24 MiB, the script fails with a "truncated member" error.

The IDP tarballs are single-stream bzip2. Decoding loops `BZ2Decompressor` over `unused_data`, so
pbzip2 multi-stream archives (some CPX projects) would work as well. Before the prefix is accepted,
the following are validated:
- tar header checksums (PaxHeaders skipped, GNU long names honoured)
- the pinned member name and size
- the full SMV header regime and the pinned per-frame values
- the padding after the closing brace

## Build and verify

- `build.sh` (scripts/irrmc_smv.py) decodes each prefix with an incremental `BZ2Decompressor` and a
  hand-written tar walker, and validates the header. It writes the pixel block unchanged to
  `samples/<id>/adsc_q315r_sn914_diffraction_frame_u16/<project>__<frame>.u16le`. It also writes
  `index/<id>/samples.jsonl`, with metadata per row: DOI, member, distance, wavelength, median,
  saturated count, zero fraction and SHA-256.
- `verify.sh` (scripts/verify_frames.py) does not import the build module. It re-derives each frame
  with `bz2.BZ2File` and the `tarfile` module in streaming mode, and re-parses the header with its
  own regex and regime table. It byte-compares each sample and recomputes the statistics and index
  fields. It checks the degeneracy floor, the sample-directory/index match and the manifest counts.

Both self-tested on synthetic single- and multi-stream tar.bz2 inputs built around a real SMV
header: byte-exact output, truncation detected (download status 10, verify failure), corrupt bz2
rejected.

## Realized output (build of 2026-11-29)

- 40 samples, 754,974,720 B, all 40 frames distinct (SHA-256 pinned).
- Frame medians range from 67 to 548 ADU. 23 of 40 frames contain saturated pixels (65535), between
  1 and 54 per frame. The other 17 have maxima between 19,431 and 53,794.
- Every frame has the same zero fraction (0.78%) and 12 constant rows. These are fixed detector
  margins and inter-module seams of the 3x3 CCD, not missing data. They are kept as they are.
- Byte-order evidence for each full frame (every 8th row): the LE neighbour difference is 4.6-15.3
  and the byte-swapped one 1,128-6,006, a ratio of 206-505x.
- **Weak frame.** `IDP01865_3q94` (10 s exposure, start at -70 degrees) is a weakly diffracting frame:
  max 2,444 and 60 pixels above 1000. Above 400 ADU it has 62 multi-pixel (at least 3 px) components
  spread over radii of 59-1000+ px from the beam centre. That is weak Bragg spots, not hot pixels or a
  blank. The first build used a floor of 100 pixels above 1000 and rejected this frame. That floor was
  set before any full frame had been seen. It is now 20, in both build and verify, which still
  rejects dark or blank frames. The next weakest frame (`IDP01801_3lgc`) has 428 pixels above 1000.

## Relation to existing families

- `empiar_10318_microed_diffraction_frames_u16` is the same measurement type (spot diffraction), but
  different physics and detector. It is 200 kV *electron* diffraction on a 4k CMOS camera, with a
  zero-modal background of about 7-19 counts and no pedestal. Here it is 12.7 keV *X-ray*
  diffraction on a fibre-optic-taper CCD, with a 40 ADU pedestal, a smooth non-zero background and
  saturation at 65535.
- `zenodo_silicon_diffraction_tiff_u16` is a single EBSD (electron backscatter) Kikuchi pattern, a
  different measurement.

The main breadth risk is that `zlsim` finds these frames close to the MicroED family. That will
only be known after the build.

## Known limitations

- The first `.img` member in tar order is not always exposure 0001 (e.g. `.0016`, `.0134`). It is
  an arbitrary frame of the sweep, which is fine for one-frame-per-crystal sampling.
- Three projects share the IDP01178 target (different crystals and ligands: 3TSB, 4MJM, 4MY9). Two
  projects from the same day (IDP00692 and IDP00832, 2008-11-21) are different targets.
- Search pagination and the archive population can drift. discover.sh reports whether a fresh run
  still reproduces the pins.
