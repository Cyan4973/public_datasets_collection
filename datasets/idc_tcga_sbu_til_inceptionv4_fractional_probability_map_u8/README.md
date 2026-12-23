# TCGA-SBU-TIL-Maps Inception-V4 2022 whole-slide TIL probability maps (uint8)

This recipe collects 1,936 complete whole-slide **tumour-infiltrating
lymphocyte (TIL) probability maps**. Each sample is the full pixel matrix of
one DICOM Segmentation object: one uint8 value per 50 × 50 µm patch of a TCGA
H&E diagnostic slide, written row-major. The value is the probability, times
255, that the patch contains TILs, as estimated by the Stony Brook (Saltz lab)
"TIL Segmentation Inception-V4 2022" CNN.
The maps come from TCGA-SBU-TIL-Maps (Zenodo DOI 10.5281/zenodo.16966285),
converted to DICOM by NCI Imaging Data Commons (IDC). They cover 23 TCGA
cancer types.

## What the numbers are

- DICOM SEG `SegmentationType = FRACTIONAL`, `SegmentationFractionalType =
  PROBABILITY`, `MaximumFractionalValue = 255`. The stored code `v` means
  probability `v / 255`.
- There is one segment, `TILs Present` (SCT 399721002, "Tumor infiltration by
  lymphocytes present"). `SegmentAlgorithmName` is `Stony Brook TIL
  Segmentation Inception-V4 2022`, with algorithm parameters `patch
  size=50 x 50 microns`.
- Each map has one frame with Rows × Columns equal to the total pixel matrix
  (e.g. 479 × 999), and PixelSpacing 0.05 mm, i.e. one pixel per patch.
- 0 covers both "no TIL probability" and the non-tissue background inside the
  slide's bounding matrix, so zeros dominate. Six probed maps had 50–71 %
  zeros, then a long low tail (1: 5–19 %, 2–5: a few % each), all 256 codes
  present, and a small spike near 253–255. The zero background is natural.
  It is **not** cropped or masked, and the index reports `zero_fraction` and
  `top_value_share` for every map. Maps that are mostly background (small
  biopsies) may reach ≥ 80 % zeros and raise a fill warning. That fill is
  part of the material, not an artefact of the recipe.

## Source and license

- IDC `analysis_results_index` row `tcga_sbu_til_maps`: `license_url
  https://creativecommons.org/licenses/by/4.0/`, `license_short_name CC BY
  4.0`, `source_DOI 10.5281/zenodo.16966285`. The IDC `index` table reports
  `license_short_name = 'CC BY 4.0'` for every series in the population.
  `download.sh` re-checks the license, the DOI, the population and every
  pinned identity on each run.
- Payload: anonymous HTTPS from the AWS Open Data bucket `idc-open-data`,
  `https://idc-open-data.s3.amazonaws.com/<crdc_series_uuid>/<crdc_instance_uuid>.dcm`.
- Citation: Bridge C., Abousamra S., Saltz J. et al. (2025),
  *TCGA-SBU-TIL-Maps: AI-derived Tumor Infiltrating Lymphocyte maps for the
  TCGA collections* [Data set], Zenodo, https://doi.org/10.5281/zenodo.16966285.
  Please also cite IDC (Fedorov et al., RadioGraphics 2023) and the
  algorithm paper (Abousamra et al., Front. Oncol. 2022,
  doi:10.3389/fonc.2021.806603).
- The Zenodo landing page could not be fetched from the authoring proxy
  (HTTP 403). The license evidence is IDC's analysis-result record.

## Population and selection

`scripts/discover.py` resolved the selection. `download.sh` does not run it.

1. IDC SQL: `seg_index JOIN index ON SeriesInstanceUID`, with
   `analysis_result_id = 'tcga_sbu_til_maps'`, `SegmentationType =
   'FRACTIONAL'`, `AlgorithmName = 'Stony Brook TIL Segmentation Inception-V4
   2022'` and `series_size_MB >= 0.032`. This gives 7,742 series out of 7,934
   FRACTIONAL maps. The 192 smallest maps (down to 6 × 8 patches) are
   dropped. The API caps responses at 5,000 rows, so the query is paged by
   `ORDER BY crdc_series_uuid LIMIT 5000 OFFSET k`, and the paged total is
   checked against `COUNT(*)`.
2. Every 4th series in `crdc_series_uuid` order is kept (ranks 0, 4, 8, …).
   That gives 1,936 maps from all 23 collections and 1,901 patients (BRCA 269,
   UCEC 136, KIRC 124, … UVM 18).
3. For each kept series, an S3 ListObjectsV2 call pins its single `.dcm`
   key, exact size and plain-MD5 ETag in `sources.tsv`. Its SHA-256 is
   enforced by `download.sh`. Discovery also range-read the headers of 64
   evenly spaced objects, and every one passed the full regime check.

Excluded regimes: the BINARY thresholded SEGs of the same algorithm (7,934),
the "Stony Brook TIL Segmentation CNN 2018" BINARY maps (5,162), and every
other IDC pathology SEG.

The download is 370,513,338 bytes. The realized primary output is
348,775,751 bytes (1,936 samples, 23 collections, 1,901 patients); median
184,800 values per map, range 21,465–457,164. Pooled zero fraction is
59.3 % (median per-map 59.7 %), pooled 255 fraction 0.3 %; 188 of 1,936 maps
have a single value (always 0, the background) at ≥ 80 % of their pixels
(worst 97.6 %); every map has at least 80 distinct codes.
The Strict v2 gate (zlsim) on the built output found no clone: nearest
family `zenodo_livox_mid360_driving_reflectivity_u8` at fdist 0.359
(threshold 0.15), best depth-3 ratio 3.62 via `zl.sparse_num`, sampled
mode share 0.68 (no fill warning).

## Scripts

- `download.sh`: runs the parser self-test, then re-checks the license,
  population and identities over SQL (about 3 MB). It runs a one-byte
  liveness GET, then fetches the 1,936 objects with `curl -fL -C - --retry 10
  --speed-limit 1024 --speed-time 120`, 8 in parallel (`DOWNLOAD_JOBS`). Each
  object must match its exact size and MD5 (= ETag) before the rename. Last,
  `til_seg.py validate-all` runs the regime check on every object and writes
  `download_inventory.json`.
- `build.sh`: `til_seg.py build` parses each object again and writes
  `samples/<id>/til_probability_map_u8/<ordinal>_<collection>_<uuid>.u8`, the
  first Rows × Columns bytes of the top-level Pixel Data. It also writes
  `samples.jsonl`, with the standard fields plus `rows`, `cols`,
  `sample_shape`, `min`, `max`, `distinct_values`, `zero_fraction`,
  `top_value`, `top_value_share`, `sha256` and provenance, and
  `filtered/<id>/ingest_stats.json`. The build fails on any degenerate map
  (fewer than 3 distinct codes) or duplicate map.
- `verify.sh`: re-derives every sample from its source object, byte for
  byte, and checks the index fields, the uniqueness and non-degeneracy of
  each map, and the manifest totals against the realized output.

The regime check, which is fatal in download, build and verify, requires:

- transfer syntax 1.2.840.10008.1.2.1 and SOP class Segmentation Storage
- FRACTIONAL / PROBABILITY with MaximumFractionalValue 255
- 8-bit unsigned MONOCHROME2 with one sample per pixel
- NumberOfFrames 1, and Rows/Columns equal to TotalPixelMatrixRows/Columns
- exactly one segment, with the pinned algorithm name
- shared PixelSpacing 0.05\0.05
- a top-level (7FE0,0010) of length Rows × Columns (plus one even-length pad
  byte when that product is odd) that ends the object

The walker handles defined- and undefined-length sequences and items. It
rejects Pixel Data nested in a sequence. It is self-tested on synthetic
streams covering both encodings and ten bad-regime variants.

The pad byte of odd-sized Pixel Data was observed as ASCII `'0'`, not NUL, in
the IDC conversions. It is dropped, not checked.
