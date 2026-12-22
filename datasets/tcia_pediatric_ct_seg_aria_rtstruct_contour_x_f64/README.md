# TCIA Pediatric-CT-SEG Varian ARIA RTSTRUCT contour vertex x (float64)

Each sample holds the x coordinate (DICOM patient LPS, millimetres) of every
ContourData vertex in one DICOM RT Structure Set from TCIA's
[Pediatric-CT-SEG](https://doi.org/10.7937/tcia.x0h0-1706) collection. The
structure sets are expert organ segmentations (29 structures) on pediatric
chest/abdomen/pelvis CT, written by Varian ARIA RTM 4.2.7.0. Values are stored
as float64 little-endian, in file order.

## Source and license

- NBIA REST API v1 (anonymous): `getSeries?Collection=Pediatric-CT-SEG&Modality=RTSTRUCT`
  for metadata, `getImage?SeriesInstanceUID=...` for one ZIP per series
  (`LICENSE` + `00000001.dcm`).
- License: CC BY 4.0. Every getSeries row carries
  `LicenseURI = https://creativecommons.org/licenses/by/4.0/`, and the embedded
  LICENSE file says "The Pediatric-CT-SEG collection is distributed under the
  CC BY 4.0 at https://creativecommons.org/licenses/by/4.0/". Both are enforced.
- Probe on 2026-12-22: 359 RTSTRUCT series, one per patient (359 patients), all
  `Varian Medical Systems` / `ARIA RTM` / `4.2.7.0`, `ImageCount = 1`, Implicit
  VR Little Endian, total DICOM size 7,700,854,590 B.

## Selection

`discover.py` sorts the listing by SeriesInstanceUID string and keeps every
9th row starting at rank 0, giving 40 series (ranks 0..351). The rule looks at
neither size nor content. The selected series total 798,089,266 DICOM bytes
(5.6 to 81.6 MB each). The ZIP transfer is about 25% of that, about 200 MB.
`pinned_series.tsv` stores ordinal, rank, StudyInstanceUID, SeriesInstanceUID
and FileSize. It does not store PatientID. The `dicom_sha256` column was filled
from the first validated download (2026-12-22) and is enforced by download,
build and verify; re-running `discover.py` writes it empty again. ZIPs are rebuilt
on every request with fresh timestamps, so their checksums are not stable, but
the DICOM member is.

## Conversion

1. `download.sh` re-validates the pins against the live listing. It fetches
   each ZIP whole into a `.part` file (NBIA ignores Range, so a retry restarts
   from zero) and validates it before renaming it. The checks are: embedded
   CC BY 4.0 LICENSE, exactly LICENSE + one `.dcm`, ZIP CRCs, the DICM
   preamble, the pinned DICOM size and sha256, the RTSTRUCT SOP
   class and modality, ARIA RTM 4.2.7.0, the pinned SeriesInstanceUID, and a
   full ContourData parse.
2. `build.sh` walks the dataset with a pure-stdlib Implicit/Explicit VR LE
   sequence walker (`scripts/rtstruct_dicom.py`, adapted from the accepted
   GammaPlan contour recipe; it handles defined- and undefined-length
   sequences). It follows ROIContourSequence > ContourSequence > ContourData.
   Each ContourData DS string is split on `\`, stripped of padding and parsed
   with `float()`. The parse requires the value count to be divisible by 3 and
   equal to `3 * NumberOfContourPoints`, and z to be constant within each
   planar contour. The x values (indices 0, 3, 6, ...) are kept and appended
   to an `array('d')`, so memory stays bounded on the 80 MB objects. Each
   structure set becomes one sample, `rtstruct_NNN.bin`.
3. `verify.sh` re-derives every sample independently: it finds ContourData
   and NumberOfContourPoints by a raw tag scan rather than the sequence
   walker, then byte-compares the result. It also re-checks structure,
   >= 1,000 distinct x per sample, |x| <= 1000 mm, duplicate samples, the
   index, stats, the floors, and the manifest totals.

## Why x only, and why float64

- z is the axial plane position and is constant within each contour. y is the
  symmetric in-plane sibling of x, in the same regime. Keeping one homogeneous
  component avoids both interleaving and sibling-clone series.
- ContourData is DS decimal text. ARIA writes 0-2 decimals (in the probe
  object: 90% 2-decimal, 9% 1-decimal, 1% integer for x). Parsing DS to
  IEEE-754 binary64 is the standard numeric interpretation, and it is the
  convention of the accepted `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`.
  Only 4.4% of values are float32-exact. The values are not rescaled to an
  integer lattice, because that would be a local remap.

## Nearest families

- `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`: same DICOM modality. It
  differs in writer (Elekta GammaPlan), imaging (brain MRI, small tumour and
  cochlea contours), precision (6-9 significant digits versus a 0.01 mm
  decimal lattice), and layout (interleaved xyz versus x only).

## Outputs

- `samples/<id>/aria_rtstruct_contour_x_f64/rtstruct_NNN.bin`, 40 files
- `index/<id>/samples.jsonl`, including per-sample contour/ROI counts, distinct
  count, min/max, sha256, source DICOM sha256, and x decimal histogram
- `filtered/<id>/ingest_stats.json`
