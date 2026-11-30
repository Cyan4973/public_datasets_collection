# AM Bench 2022 IN718 serial-sectioning EBSD orientation maps (float32)

Per-pixel crystal orientation maps from the AM Bench 2022 (AMB2022-01)
serial-sectioning EBSD experiment on a laser-powder-bed-fusion IN718
nickel-superalloy specimen, published by NIST as
[mds2-2767](https://doi.org/10.18434/mds2-2767). Each polished serial
section was mapped by SEM-EBSD on a 750 x 750 grid at 1.0 um step. The
Kikuchi patterns were indexed with EMsoft 5.0 dictionary indexing and
then orientation refinement, and the results were exported as one Oxford
CHANNEL5 `.ctf` text file per section.

This recipe takes **28 evenly spaced sections** out of the 512 and emits
four float32 rasters per section:

| series | `.ctf` column | meaning | realized range |
|---|---|---|---|
| `ebsd_euler1_f32` | Euler1 | Bunge phi1, degrees | 0-360 |
| `ebsd_euler2_f32` | Euler2 | Bunge Phi, degrees | 0-61.53 |
| `ebsd_euler3_f32` | Euler3 | Bunge phi2, degrees | 0-360 |
| `ebsd_di_dot_product_f32` | MAD | dictionary dot product (header `MAD=CI`) | 0.7774-0.8921 |

Sample: one 750 x 750 (562,500 values, 2,250,000 bytes) row-major
little-endian float32 raster per section per series, 28 per series, 112 in
total, 252,000,000 bytes. Download: 28 `.ctf` files (890,866,704 bytes) plus
the 4.7 MB RMM metadata JSON.

## Source and selection

- Record: NIST RMM `ark:/88434/mds2-2767`, version 1.2.1. Per-file size and
  sha256 are taken from the record and pinned in `sections.tsv`.
- Files: `Section Data/EBSD_Indexed Sections/LEROY_0118_EBSD_1_Section_<N>_DI_REFINED_masked.ctf`.
  There are 512 sections (13-525; section 95 is absent). Each file is about
  31.8 MB.
- Selection: the sorted section list indexed at `round(i*511/27)` for
  `i = 0..27`, which gives N = 13, 32, 51, 70, 89, 109, 128, 146, 165, 184,
  203, 222, 241, 260, 279, 298, 317, 336, 355, 374, 393, 411, 430, 449, 468,
  487, 506, 525. That is about every 19th section, roughly 40 um apart at
  the 2.12 um mean section thickness, covering the whole stack from the
  baseplate into the 2.5 mm leg. Adjacent sections (2 um apart) would be
  near-duplicate maps; spacing them out reduces correlation between samples.
  Columnar AM grains still continue across several selected sections.
- Not used: `Section Data - Warped and Registered/EBSD_CTF_RegisteredtoALL`
  (the same sections re-gridded after warping and registration, so
  duplicates), the raw pattern HDF5 files, BSE, optical and XRCT images, and
  the DREAM.3D reconstructions.

## Conversion

The `.ctf` header is checked to be the pinned EMsoft
`v. 5_0_20220217` export: JobMode Grid, XCells = YCells = 750,
X/YStep = 1.0000, one Ni phase in space group 225. The column line must be
exactly `Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS`. Every file
must then hold exactly 562,500 rows in row-major scan order. Euler1, Euler2,
Euler3 and MAD are parsed from their decimal strings and rounded to the
nearest IEEE-754 float32.

**EMsoft X/Y label quirk.** In all 28 files the X/Y labels are written with an
off-by-one. Row 0 is labelled (0, 0), and row k >= 1 is labelled
`((k-1) mod 750 + 1, (k-1) div 750)`. So the X labels run 1..750, not 0..749:
row 750 is labelled (750, 0) and row 751 is labelled (1, 1). The physical
order is still plain row-major, with row k at `(k mod 750, k div 750)`. Two
checks support this. First, X = 750 is outside the declared 750-cell grid.
Second, the pixel labelled (750, y) is the first pixel of the next scan line,
not the end of line y. In sections 13, 260 and 525, its orientation was closer
to the pixel directly below it than to the end-of-line pixel before it on
660-688 of 748 lines. The first and last rows (labels (0, 0) and (749, 749))
also fit this reading. `build.sh` and `verify.sh` each require exactly this
label sequence on every row; any other sequence is fatal. The emitted rasters
use the physical row-major order, and the labels themselves are not emitted.

The source strings have at most 3 fractional digits for the Euler angles
and 5 for MAD. `verify.sh` checks that every stored float32, formatted back
to that many digits, gives exactly the published decimal, so float32 holds
the published values faithfully. Index `min`/`max` are computed from the
stored float32.

Columns that are not emitted:
- BC and BS: EMsoft's 0-255 OSM and IQ pattern-quality integers. The local
  corpus already has u8 band-contrast/band-slope rasters
  (`zenodo_nakhlite_ebsd_band_contrast_slope_u8`).
- Phase, Bands and Error: constants or flags. Phase is always 1 and Bands
  is always 0 in the probes.
- X and Y: the grid coordinates.

## Missing values and masking

The maps have no missing cells. EMsoft flags pixels outside its quality mask
with `Error = -3`. These pixels keep a solved but noisy orientation and a
lower dot product, and they are **kept unchanged** because they are part of
the native map. The per-section `Error = -3` share is stored in the index
(`masked_error_minus3_fraction`) and in
`filtered/<id>/ingest_stats.json`, and `verify.sh` prints it. In range
the realized build, the share falls into two groups:

| sections | `Error = -3` share |
|---|---|
| 13, 32, 51, 70, 89, 109, 128, 146, 165, 184 | 0.03%-0.05% |
| 203, 222, 241, 260, 279, 298, 317, 336, 355, 374, 393, 411, 430, 449, 468, 487, 506, 525 | 21.1% (203), 23.8% (222), then 28.1%-38.2% |

The mean over all 28 sections is 19.9%. From section 203 on, the masked
pixels form contiguous blocks along the right and bottom edges of the window,
growing into an L shape that covers the whole bottom rows and up to about a
third of the width. This looks like specimen edge or off-specimen area at the
edge of the scan window (judged from coarse 50 x 50 block maps of sections 203
and 355); the record does not explain why. Inside these blocks the orientation
is mostly noise. In section 355, only 8.4% of horizontally adjacent masked
pixel pairs have Euler angles within 5 degrees in total, against 81.8% of
unmasked pairs. The dot product there is lower (mean 0.807, against 0.835
unmasked). So in 18 of the 28 sections, roughly a quarter to a third of each
raster is near-random orientation values, not grain structure. This is how
EMsoft publishes the masked map, and this recipe does not remove or replace
those pixels. Users who want only the indexed microstructure can use
`masked_error_minus3_fraction` to pick the clean sections. The per-pixel mask
itself is not emitted.

Malformed rows, non-finite or out-of-domain values (Euler1/Euler3 outside
[0, 360], Euler2 outside [0, 180], MAD outside [0, 1]), a wrong row count or
off-label/off-order rows are fatal. Nothing is clamped, wrapped, imputed or dropped.

## Scripts

- `download.sh` fetches the RMM record and re-checks its id, DOI, title,
  license (`https://www.nist.gov/open/license`), accessLevel `public`, and
  the listed size and sha256 of each pinned file. It then fetches the 28
  files with resumable curl and checks size, sha256 and the header, column
  line and grid corners (`scripts/check_ctf_header.py`).
- `build.sh` (`scripts/build_ebsd.py`) stream-parses the files and writes
  the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_ebsd.py`) uses an independent whole-file text
  parser. It re-checks sha256s, scan order, digit counts, nearest-float32
  bytes and decimal round-trips, then the index fields, and rejects
  degenerate samples (fewer than 1,000 distinct values, or one value
  covering more than half the pixels). It also checks manifest totals.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/nist_ambench2022_in718_ebsd_euler_angles_f32/`.

## License

The RMM record's license field is `https://www.nist.gov/open/license`. That
page says: "Data/works created by NIST employees that are not covered by
the Standard Reference Data Act are subject to 17 U.S.C. §105 and generally
are not subject to copyright protection within the United States." The
bundled README says the data are "publicly available according to the NIST
statements of copyright, fair use and licensing".

Most authors are Air Force Research Laboratory (US Government) or NIST
employees. The others are one BlueHalo contractor at AFRL and two LLNL
co-authors. The data may be subject to foreign copyright. Cite:

Schwalbach EJ, Chapman MG, Shah MN, Uchic MD, Hrabe N, Kafka OL, Moser NH,
Lane B, Carson R, Belak J, Levine LE (2024). *AM Bench 2022: IN718 Serial
Sectioning and X-ray Computed Tomography Measurement Data.* NIST,
https://doi.org/10.18434/mds2-2767.

## Notes and caveats

- The source is ASCII text. float32 is a representation choice for 3- and
  5-decimal values: the nearest float32 reproduces each published decimal
  (checked for every value). Binary EBSD formats such as Oxford h5oina also
  store Euler angles as 32-bit floats.
- The novelty is a new quantity: crystal-orientation fields. The local
  corpus has EBSD Kikuchi patterns (u8/u16) and u8 band-contrast/band-slope
  rasters, but no orientation maps at any width.
- All samples share one specimen, one acquisition and indexing pipeline, one
  grid and one column layout. The three Euler series share degree units and
  the in-grain-smooth, boundary-jump structure. The dot-product series is
  the matching confidence from the same indexing run.
