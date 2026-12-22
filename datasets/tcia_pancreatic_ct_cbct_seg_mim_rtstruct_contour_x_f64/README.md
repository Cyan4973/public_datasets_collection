# TCIA Pancreatic-CT-CBCT-SEG MIM RTSTRUCT contour vertex x (float64)

This recipe takes all 130 DICOM RT Structure Sets (RTSTRUCT) in TCIA's
*Pancreatic-CT-CBCT-SEG* collection (DOI 10.7937/TCIA.ESHQ-4D90, CC BY 4.0).
Each sample is one complete structure set: the **x** coordinate of every
ContourData (3006,0050) vertex of every contour of every ROI, in file order,
stored as float64 little-endian millimetres in the DICOM patient (LPS) frame.

## What the numbers are

The data covers 40 patients with locally advanced pancreatic cancer treated
with breath-hold radiotherapy. The collection page says a radiation oncologist
drew organ-at-risk contours on each scan: (1) the stomach with the first two
duodenal segments, and (2) the remaining small bowel. Medical physicists
reviewed the contours. The objects also carry MIM `LUNG_L`/`LUNG_R` structures
and a volume-of-interest `ROI` structure, which the collection page does not
describe.

**ROI composition (by x-value count, from StructureSetROISequence ROIName).**
The undescribed lung structures dominate the stream:

| ROIName | samples | x values | share |
|---|---:|---:|---:|
| `LUNG_R` | 120 | 8,011,205 | 40.3% |
| `LUNG_L` | 120 | 6,006,952 | 30.2% |
| `Stomach_duo_CBCT` + `Stomach_duo_planCT` | 80 + 40 | 2,271,305 | 11.4% |
| `Bowel_sm_CBCT` + `Bowel_sm_planCT` | 80 + 40 | 2,098,951 | 10.6% |
| `ROI` (volume of interest) | 50 | 1,164,722 | 5.9% |
| `StomachDuoObs1/2`, `BowelSmObs1/2` (observer study) | 10 each | 324,241 | 1.6% |

So `LUNG_L`+`LUNG_R` make up **70.5%** of all values (14,018,157 of
19,877,376). The oncologist-drawn stomach/duodenum and small-bowel OARs
described on the collection page make up about 22% (about 24% with the
observer-study copies). The lung contours are MIM structures that the
collection page never mentions, so their provenance (manual or MIM
auto-segmentation) is unknown. The index records `roi_x_value_counts` per
sample, and ingest_stats.json records `x_values_by_roi_name`.

| SeriesDescription | count | MIM | content |
|---|---:|---|---|
| `BSPC_LL_LR_ROI_SDPC` (+1 variant spelling) | 40 | 6.9.7 | planning CT |
| `BSCB_LL_LR_SDCB` (+1 variant spelling) | 80 | 6.9.7 | two daily CBCT fractions per patient |
| `BSO1_BSO2_ROI_SDO1_SDO2` | 10 | 7.1.6 | v2 observer study: two observers on an original-format CBCT |

Every object has Manufacturer `MIM Software Inc.` and model `MIM`, is Implicit
VR Little Endian, and uses undefined-length sequences and items with delimiters
throughout. The walker handles that layout and was checked against 7 real
objects. All contours are `CLOSED_PLANAR`.

**Oblique planes.** Four MIM 7.1.6 observer-study sets are drawn on
non-axial planes, so z varies within each contour. The contours are still
exactly planar: the largest vertex distance from the best plane is 0.0008 mm,
which is the 3-decimal DS rounding. The tilt axis differs between the four
(median unit plane normal, oriented with nz > 0):

| ordinal | median normal (nx, ny) | max tilt | tilt axis | x values | distinct x |
|---|---|---:|---|---:|---:|
| 006 | (0.000, −0.034) | 2.02° | x | 77,004 | 711 |
| 086 | (+0.035, 0.000), \|nx\| ≤ 0.037 | 2.13° | y | 49,165 | 13,233 |
| 041 | (+0.0013, 0.000) | 0.13° (typically ~0.07°) | y | 51,967 | 11,607 |
| 025 | (−0.018, +0.023), \|nx\| ≤ 0.020, \|ny\| ≤ 0.023 | 1.75° | x and y | 52,355 | 15,384 |

Only 006 is tilted about the x axis, so its x values stay on the in-plane
pixel lattice. In 086, 041 and 025 the plane is tilted about y (025 also about
x), so the voxel-boundary x positions shift from plane to plane. These three
samples have 11,607-15,384 distinct x values, while every other sample has at
most 1,491. Their x streams are therefore less staircase-like than the rest.
They are kept: they hold 153,487 values (0.77% of the total), with the same
writer, the same 0.001 mm lattice and the same unit. They are listed here so
users can drop them if needed. The index records `oblique_contour_count`,
`max_contour_tilt_deg`, and `plane_normal_median_x/_y`,
`plane_normal_max_abs_x/_y` and `oblique_plane_normal_median_x/_y` per sample.

The constant-z check was replaced with a planarity check (Newell plane,
residual ≤ 0.005 mm) and a near-axial check (tilt ≤ 10°). verify.sh repeats
both independently with a least-squares z = a + b·x + c·y fit (residual
≤ 0.006 mm, tilt ≤ 10°).

MIM contours trace voxel boundaries. Consecutive x values therefore step by
multiples of the image pixel spacing (the most frequent steps in the probes are
±0.227/±0.228 mm, then 0, then ±0.911 mm) and form long staircase runs. DS
tokens carry at most 3 fractional digits with trailing zeros dropped, so 3-6
significant digits (for example `30.273`, `-51.514`, `48.991`). The values lie
on a 0.001 mm decimal lattice, and verify.sh checks this. Only about 1% of the
values are exactly representable in float32.

**MIM 6.9.7 vs 7.1.6.** Both versions write the same DS convention (≤3
decimals, shortest form). The only spelling difference seen is zero, written
`0` in 6.9.7 and `0.0` in 7.1.6, and both parse to the same binary64 +0.0. The
7.1.6 observer sets sit on a different image frame (z about −65…+55 instead of
+100…+320), but x is in the same range and on the same lattice. So all 130 are
kept as one family (see the oblique-plane caveat above for three of them). The index records `source_software_version` for every
sample.

**Why x only.** y is an in-plane sibling of x, with the same lattice, writer
and process: emitting it would create a sibling clone. z is constant within
each axial contour plane (and nearly so on the ≤2.13° oblique planes), so it is a
step-like stream and not a third coordinate regime. The
recipe emits one homogeneous component.

## Probe results (authoring, 2026-12-22)

| DICOM bytes | MIM | description | contours | x values | distinct x |
|---:|---|---|---:|---:|---:|
| 980,108 | 7.1.6 | observer study | 245 | 42,797 | 413 |
| 1,979,352 | 6.9.7 | CBCT | 211 | 102,124 | 1,473 |
| 1,994,514 | 6.9.7 | CBCT | 191 | 103,086 | 1,489 |
| 2,186,342 | 7.1.6 | observer study | 311 | 96,569 | 646 |
| 2,314,196 | 6.9.7 | planning CT | 254 | 119,888 | 1,491 |
| 3,265,634 | 6.9.7 | planning CT | 296 | 145,659 | 1,124 |
| 6,536,160 | 6.9.7 | CBCT | 435 | 291,101 | 1,214 |

zlib -9 compresses x by 11.7-19.7×.

**Copies between structure sets of the same patient.** Each contour is keyed
by the sha1 of its packed float64 (x, y, z) ContourData. This key does not
depend on where the contour sits in the stream. (An earlier version of this
README used fixed-stride windows of the x stream. That metric depended on
alignment and badly under-counted copies, so it was removed.)

- **Dataset level:** 745,105 of 19,877,376 x values (**3.75%**) lie in
  contours whose exact (x, y, z) key already occurs in an earlier-ordinal
  sample. 97.4% of these redundant values are `LUNG_L` (249,605) and `LUNG_R`
  (476,407). The rest are `Bowel_sm_CBCT` 12,855, `Stomach_duo_CBCT` 3,652,
  `Stomach_duo_planCT` 1,731 and `Bowel_sm_planCT` 855.
- **Translation-invariant check:** keying each contour on its integer
  milli-mm x and y delta sequences (and point count) instead gives 890,233
  values (4.48%). So only a small amount of extra copying is hidden by pure
  translation.
- **Per pair (150 within-study pairs):** the share of the smaller sample's x
  values that lie in contours whose key also occurs in the other sample. Mean
  3.4%, median 0%. The largest are 038/044 89.2%, 010/062 73.4%, 061/101
  60.4%, 053/055 51.1%, 032/104 and 032/117 46.9%, 104/117 43.4%, 030/121
  29.2% and 003/091 27.2%.
- **Per sample:** `exact_copy_value_share` in the index is the share of a
  sample's x values in contours that also occur verbatim in any other sample.
  Six samples exceed 0.5: 038 0.89, 044 0.74, 062 0.73, 010 0.61, 101 0.60 and
  055 0.51.

The copies are mainly MIM `LUNG_L`/`LUNG_R` contours carried verbatim between
a patient's planning-CT set and CBCT sets. The bowel and stomach OARs, which
are redrawn per scan, are almost never copied. All 130 natural records are
kept, as the screener instructed. verify.sh recomputes the redundant count
and every per-sample and per-pair copy count from its own raw tag scan, and
fails if redundancy exceeds 10%. `ingest_stats.json` also keeps the per-pair
shared exact (x, y, z) vertex-set share (mean 5.96%, max 90.1%).

**Strict v2 (full output, 130 samples, 2026-12-22 build):**

- verdict STRONG; best_bf 52.6 (`zl.range_pack`) vs production geomean 34.9,
  a gap of −30.6%
- nearest family: `fare_amount_usd_f64` at fdist 0.33 (d_bf 1.65, not a clone)
- no sibling clones and no fill or interleave warnings
- the GammaPlan contour family `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`
  is not among the nearest neighbours

**Realized scope:**

- 130 samples, 37,734 contours, 19,877,376 x values, 159,019,008 bytes
- per-sample values: min 38,001, median 138,361.5, max 347,221
- by MIM version: 6.9.7 has 120 samples and 19,262,359 values; 7.1.6 has 10
  samples and 615,017 values
- ROI share: `LUNG_L`+`LUNG_R` 70.5%, stomach/duodenum 11.4%, small bowel
  10.6%, `ROI` 5.9%, observer structures 1.6%
- exact-contour redundancy across samples: 745,105 values (3.75%), 97.4% of
  it lung
- 4 samples (all MIM 7.1.6 observer sets) contain 975 oblique contours, with
  tilt at most 2.13°. 3 of them (025, 041, 086, 0.77% of values) are tilted
  about y and have 11,607-15,384 distinct x values
- distinct x per sample: minimum 405, maximum 1,491 outside 025/041/086

## Conversion

1. Unpack the getImage ZIP (`LICENSE` + `00000001.dcm`).
2. Read the Part 10 meta header and require Implicit or Explicit VR LE.
3. Walk the dataset, including defined- and undefined-length sequences and
   items, down to ROIContourSequence > item > ContourSequence > item >
   ContourData.
4. Split each DS value on `\` and strip space/NUL padding. Require each token to
   match `-?digits(.d{1,3})?`, apply `float()`, keep `values[0::3]`, then
   `struct.pack('<d')`.
5. Concatenate all contours in file order, one sample per RTSTRUCT.

The conversion does no resampling, rescaling, reordering or deduplication. The
closing vertex is kept as written.

## Selection and homogeneity

The selection is the whole RTSTRUCT population of this one collection: one TPS
writer (MIM), one DS convention, one anatomy and one coordinate unit. Other
TCIA RTSTRUCT collections are excluded on purpose, because they use different
writers and number lattices (for example the free-form 7-decimal GammaPlan
vertices of the accepted Vestibular-Schwannoma-SEG recipe).

`pinned_series.tsv` lists ordinal, StudyInstanceUID, SeriesInstanceUID, DICOM
FileSize, MIM version, SeriesDescription and the DICOM sha256, sorted by
SeriesInstanceUID. PatientID is not copied.

The DICOM sha256 is pinned for all 130 objects. Authoring pinned 7 probed
objects. After the first full download, the remaining 123 were filled from the
`downloads/<id>/dicom_sha256.tsv` that download.sh wrote. The fill re-ran
`discover.py` offline on the downloaded listing; columns 1-6 came out
byte-identical, and all 7 earlier pins matched. ZIP checksums cannot be pinned
because NBIA regenerates each ZIP with fresh timestamps: two fetches of one
series gave different ZIP sha256 values but byte-identical DICOM payloads.
download.sh and build enforce the pinned DICOM sha256, and verify.sh requires
it for every object. `discover.sh` / `discover.py` regenerate the pin file from
the live listing.

## Run

1. `bash staging/tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64/download.sh`
   (1 listing call plus 130 getImage calls, about 91 MB of ZIPs holding
   422,956,282 DICOM bytes)
2. `bash staging/tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64/build.sh`
3. `bash staging/tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64/verify.sh`

Outputs:

- `samples/<id>/mim_rtstruct_contour_x_f64/rtstruct_NNN.bin`
- `index/<id>/samples.jsonl`, with the standard fields plus:
  - contour, ROI, z-plane and distinct-value counts
  - min/max (from the stored float64)
  - sample and DICOM sha256
  - source Study/SeriesInstanceUID, SeriesDescription and MIM version
  - `roi_names`, `roi_x_value_counts`
  - `exact_copy_x_values`, `exact_copy_value_share`
  - plane-normal x/y medians and maxima (tilt axis)
- `filtered/<id>/ingest_stats.json`: totals, per-version counts, ROI
  composition, dataset-level redundant counts (exact, by ROI,
  translation-invariant), within-patient pair table

## Validation

**download.sh**

- Checks the pin-file sha256 and runs the parser selftest. The selftest covers
  synthetic implicit/explicit VR with defined/undefined lengths, plus negative
  tests for 4-decimal and exponent tokens, a count not divisible by 3, open
  contours, non-planar and steeply tilted (>10°) contours (and a positive
  ~2° tilted case), the wrong vendor, a sha mismatch and truncation.
- Re-validates every pin against the live listing.
- Checks each ZIP before renaming it into place:
  - exactly LICENSE + one .dcm, with a valid zip CRC
  - the CC BY 4.0 sentence in the embedded LICENSE
  - the DICM preamble
  - the pinned size and DICOM sha256
  - RTSTRUCT SOP class and modality
  - `MIM Software Inc.`/`MIM` and the pinned version
  - the pinned SeriesInstanceUID
  - a full contour parse

**build.sh** repeats the object checks and records the ROI composition, the
plane orientation and the contour-copy statistics.

**verify.sh** re-derives every sample with a raw tag scan rather than the
build's sequence walker, and byte-compares the result. It then checks:

- count %3 and per-contour point counts
- constant z, or near-axial planarity (least-squares fit), per contour
- the token form and the 0.001 mm lattice
- |x| ≤ 1000 mm
- ≥ 50 distinct x per sample
- no duplicate samples
- the floors
- index, stats and manifest totals
- the contour-copy accounting, recomputed from the raw scan: the dataset
  redundant count, every per-sample `exact_copy_value_share` and every
  per-pair count must match the build. Redundancy must be ≤ 10%.
- per-sample ROI counts sum to `value_count`, and the plane-normal fields stay
  within the 10° bound

## License and safety

CC BY 4.0, from three sources: the live NBIA series metadata, the LICENSE file
inside every ZIP, and the TCIA collection page. Cite the DOI above. TCIA's data
usage policy forbids re-identification. The data is de-identified, imaging-derived
geometry of human patients. Samples carry only coordinates, never names, IDs or
dates.
