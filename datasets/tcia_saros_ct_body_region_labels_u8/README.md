# SAROS CT body-region segmentation labels (uint8)

Manually corrected per-voxel **body-region class labels** from SAROS, a sparse
whole-body CT segmentation dataset published by UMEssen on The Cancer
Imaging Archive. The recipe takes 50 evenly spaced cases from v2 and emits
each case's **annotated axial slices** as one raw `uint8` sample.

- Landing page: https://www.cancerimagingarchive.net/analysis-result/saros/
- DOI: [10.25737/SZ96-ZG60](https://doi.org/10.25737/SZ96-ZG60)
- License: **CC BY 4.0**. The landing page's data-access table lists
  "SAROS Segmentations (NIfTI and ZIP)" and the "Segmentation Information
  Spreadsheet" with License "CC BY 4.0", linked to
  creativecommons.org/licenses/by/4.0. It also says users must follow the
  TCIA Data Usage Policy. Only the segmentations are used. The source CT
  images are never downloaded: they carry mixed licenses, some of them
  restricted.

## Citation

> Koitka, S., Baldini, G., Kroll, L., van Landeghem, N., Haubold, J., Sung
> Kim, M., Kleesiek, J., Nensa, F., & Hosch, R. (2023). *SAROS – A large,
> heterogeneous, and sparsely annotated segmentation dataset on CT imaging
> data (SAROS)* (Version 2) [Data set]. The Cancer Imaging Archive.
> https://doi.org/10.25737/SZ96-ZG60

> Koitka, S. et al. (2024). *SAROS: A dataset for whole-body region and organ
> segmentation in CT imaging.* Scientific Data 11.
> https://doi.org/10.1038/s41597-024-03337-6

## Source and pinning

| resource | URL | pin |
|---|---|---|
| v2 NIfTI zip | `.../wp-content/uploads/SAROS-Collection-NIfTI-files-v2_03-70-2024.zip` | 91,193,563 B; ETag `"56f80db-613198b0c1a73"` (advisory); SHA-256 of central directory + EOCD (bytes 90,425,173..end) `2a5af29f…ffa0a`; every member's CRC-32 is checked on read |
| Segmentation-Info CSV | `.../wp-content/uploads/Segmentation-Info_09-29-2023.csv` | 180,787 B, SHA-256 `66d93245…6a92e` |
| landing page | `/analysis-result/saros/` | must contain the CC BY 4.0 text, the CC link, the DOI and the v2 zip link |

The whole-zip SHA-256 was pinned from the first driver download
(2026-12-16): `b509ff70fa69673b0697dac711a92b0e04476780feadf089927a7c8fcd7037e5`.
`download.sh` enforces it, together with the size and central-directory pins.

Do **not** use the legacy wiki URL
(`wiki.cancerimagingarchive.net/.../157287899`): it serves v1, which is
all-uint8 and predates some small label corrections. The TCIA `wp-content`
upload URLs may move if the site is restructured. In that case, re-resolve
the URLs from the landing page and keep the size and central-directory pins.

Archive layout, read from the central directory: 5,222 entries.

- 900 `case_XXX/body-regions.nii.gz`: used.
- 809 `case_XXX/body-parts.nii.gz`: ignored. They hold a different 6-class
  quantity and must not become a second series.
- Directory entries, `.DS_Store` and `__MACOSX/._*` resource forks: ignored.

Members use the data-descriptor flag (bit 3), so their sizes come from the
central directory. Python `zipfile` does this.

## Quantity

Each NIfTI-1 volume is 512 × 512 × N axial slices at 5 mm, with N between
about 36 and 202. Pixel spacing in the plane is about 0.54-0.98 mm. Labels:

| code | class | code | class |
|---|---|---|---|
| 0 | background / outside body | 7 | pericardium |
| 1 | subcutaneous tissue | 8 | breast implant |
| 2 | muscle | 9 | mediastinum |
| 3 | abdominal cavity | 10 | brain |
| 4 | thoracic cavity | 11 | spinal cord |
| 5 | bones | 12 | thyroid glands |
| 6 | parotid glands | 13 | submandibular glands |
| 255 | **ignore: slice not annotated** | | |

SAROS annotates every fifth axial slice, and sometimes the last slice as
well. Every other slice is filled entirely with 255.

## Conversion

1. Sort the 900 body-regions case ids. Take the cases at
   `floor(i*900/50)` for `i = 0..49`: case_000, case_018, …, case_882.
   SAROS case ids are grouped by region, so this gives 17 abdomen, 17
   thorax and 16 whole-body cases from 14 TCIA source collections.
2. Read each member with `zipfile` (CRC-32 checked), then `gzip.decompress`
   it.
3. Parse the NIfTI-1 header by hand and check that:
   - `sizeof_hdr` is 348 and the magic is `n+1`
   - `dim[0]` is 3
   - `datatype` is 2 (uint8) or 512 (uint16), with the matching `bitpix`
   - `vox_offset`, read as a float, is integral and at least 352
   - `scl_slope` is 0 or 1, with `scl_inter` 0
   - the payload length is exact
4. v2 mixes datatypes: in the probe, cases 306, 378, 432, 450, 540 and 576
   are uint16, the rest uint8. For uint16 cases, check that every high byte
   is zero, then keep the low byte. This narrowing is lossless: label codes
   are ≤ 255, and v1 stored the same codes as uint8.
5. Check that every value is in {0..13, 255}.
6. Drop every z-slice that is entirely 255. The build **fails** if a kept
   slice still contains a 255, so emitted samples hold only codes 0-13.
   All-background annotated slices (air beyond the body) are real
   annotations. They are kept, and verify reports them.
7. Write the kept slices in native stored order (x fastest, then y, then
   kept slice) to `samples/<id>/saros_body_region_label_u8/case_XXX.bin`.
   Each index row records the shape `[kept, 512, 512]`, the kept slice
   indices, the native shape and datatype, the pixdim, and the TCIA
   collection, anatomic region and orientation code from the
   Segmentation-Info CSV.

Native orientation is left as is. Most cases are LPS; the 4 selected
Pancreas-CT cases are LAI. Nothing is resampled or reoriented.

Fill, from the realized build: background (0) is 65.5% of all emitted
voxels. Per case it ranges from 28.8% (case_018, C4KC-KiTS abdomen) to
85.2% (case_630, QIN-HEADNECK whole body). Six whole-body cases are above
80% background (612, 630, 648, 702, 738, 828). Whole-body scans have a
narrow body cross-section over many slices, plus a few all-air slices at
the ends. Native volumes, which include the ignore slices, would be about
79% value 255. That is one reason the ignore slices are removed. Verify
reports 9 annotated slices that are entirely background, in 4 cases (288,
432, 468, 882). Code 8 (breast implant) does not occur in the 50 selected
cases. The 13 other codes do.

## Expected scope

The realized scope is 50 samples (17 abdomen, 17 thorax, 16 whole body,
from 14 TCIA collections). Each holds 8-42 annotated slices of 262,144
voxels, so samples are 2.1-11.0 MB (median 4,194,304 B). The total is
284,426,240 B of primary output. The full population (900
cases, about 5.4 GB of annotated voxels) is far over the target, so
evenly spaced case selection keeps the output bounded while covering all
three anatomic regions.

## Scripts

- `download.sh` fetches the landing page (license check), the CSV (size and
  SHA-256) and the zip (resumable `curl -C -` with stall limits). It then
  checks the zip's size and central-directory SHA-256, and runs
  `scripts/saros.py check-zip`. That step checks the CRC-32 and NIfTI
  header of all 900 volumes, and fully decodes the 50 selected volumes to
  check their label range.
- `build.sh` runs `scripts/saros.py build`, from local files only.
- `verify.sh` runs `scripts/saros.py verify`. It re-derives the selection
  and every sample from the zip through a separate header and array path,
  then compares the SHA-256, kept-slice indices and shapes. It also checks
  that no 255 remains, that every sample uses codes 0-13 only, that no
  sample is constant, that at least 8 labels appear overall, and the
  floors, the 1 GB cap, and the manifest and ingest-stats totals.
