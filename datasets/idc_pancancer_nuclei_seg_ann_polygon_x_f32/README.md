# IDC Pan-Cancer-Nuclei-Seg DICOM ANN: nucleus polygon vertex x (float32)

Native float32 column coordinates of the automatically segmented nucleus
contours on 36 TCGA H&E diagnostic whole-slide images. Each sample is one
DICOM Microscopy Bulk Simple Annotations (ANN) object, i.e. the complete
Pan-Cancer-Nuclei-Seg nucleus polygon set of one slide, reduced to the x half
of its `PointCoordinatesData`.

- Source: NCI Imaging Data Commons (IDC), public AWS bucket `idc-open-data`,
  analysis result `pan_cancer_nuclei_seg_dicom` ("Pan-Cancer-Nuclei-Seg-DICOM",
  doi:10.5281/zenodo.11099004), converted by IDC with highdicom 0.22
  (`idc-sm-annotations-conversion`) from the Stony Brook Pan-Cancer-Nuclei-Seg
  CNN segmentations (doi:10.7937/TCIA.2019.4A4DKP9U).
- License: CC BY 4.0. Evidence: `analysis_results_index.parquet` of
  idc-index-data release 26.0.0 (pinned sha256 `e940008f…3e7e`, fetched by
  `download.sh`), row `pan_cancer_nuclei_seg_dicom`: `license_short_name =
  'CC BY 4.0'`, `license_url = https://creativecommons.org/licenses/by/4.0/`.
  `idc_index.parquet` of the same release lists `CC BY 4.0` for all 6,065
  `tcga_*` ANN series.
- Scope: 36 slides from 11 TCGA collections (brca 5, cesc 1, coad 9, gbm 1,
  luad 2, lusc 3, paad 1, prad 5, read 5, skcm 2, stad 2). The download is
  573,230,652 bytes (36 objects of 3.4-24.7 MB) plus the 29,538-byte license
  index. The output is 69,706,874 float32 values (278,827,496 bytes), from
  408,789 to 3,002,634 values per slide (median 2,005,030), 1,902,285
  polygons in total; x ranges over 1 to 187,999 px.

## Material

Each ANN object holds one annotation group (label `Nuclei`, `AUTOMATIC`,
algorithm `Pan-Cancer-Nuclei-Seg`, GraphicType `POLYGON`,
AnnotationCoordinateType `2D`). `PointCoordinatesData (0066,0016)` (VR OF,
little-endian float32) stores `[x0, y0, x1, y1, …]` in the referenced slide's
total-pixel-matrix pixels. `LongPrimitivePointIndexList (0066,0040)` (OL)
gives the 1-based start of each polygon. There are about 31 vertices per
nucleus, consecutive x values step by 0 or ±1 to 3 px, and polygons follow the
segmentation tile order (4000-px tiles). The x stream is emitted unchanged.
The y half (its symmetric sibling), the offsets, and the `Area` measurements
are dropped. The offsets are only cross-checked.

## Lattice class and selection (one regime only)

Across the collection, the coordinate lattice depends on the slide: integer
pixels on most 40x slides, 0.5 px on many 20x GBM slides, and mixed
0.1/0.2/0.3… fractions on rescaled slides. This recipe keeps **only the
integer-lattice class on base-resolution slides with 0.23–0.25 µm pixels**.
Selection was done once at authoring time and is pinned in `slides.tsv`:

1. `idc_index.parquet` (26.0.0, read via HTTP ranges): `Modality = ANN`,
   `collection_id` like `tcga_*`, `analysis_result_id =
   pan_cancer_nuclei_seg_dicom`, `series_size_MB` in 3–30. Smaller objects
   are preferred so the set has more slides.
2. Probe: S3 ListObjectsV2 on the series prefix (one `.dcm` per series), then
   five 48 KB range reads spread through `PointCoordinatesData` (0, 25, 50,
   75 and 97 %). An object is kept only if every probed x and y is an integer.
3. `sm_index.parquet` (26.0.0): the referenced slide (`ContainerIdentifier`)
   must have a unique SM series with `min_PixelSpacing_2sf` of 0.00023 or
   0.00025 mm. This excludes the 0.5 µm (10x/20x) slides. The slide's
   `max_TotalPixelMatrixColumns/Rows` and series UID are pinned for the range
   and identity checks.
4. Size 3–25 MB. Per collection, the first 6 by `crdc_series_uuid` order.

`slides.tsv` pins, for each object: collection, slide barcode, series UUID,
object key, size, SHA-256 (the S3 full-object checksum), S3 ETag (plain MD5),
referenced slide series UID, matrix size, and pixel spacing.

The probes did not read every value, and the first download showed why that
matters: TCGA-G2-AA3D-01Z-00-DX1 (blca) is integer-valued except for one
contiguous block of 8,721 vertices (about 0.35 %, a single rescaled
segmentation tile) on a 0.1-px lattice. Such tiles can sit inside slides
that otherwise pass. So the candidate list was widened to all 76
probe-passing objects (1,326,561,244 bytes). `download.sh` validates every
complete object. An object that is structurally valid but holds any
non-integer coordinate is excluded as a whole (its bytes are deleted and the
reason goes to `downloads/<id>/excluded/<slide>.txt`). Values are never
filtered. Any other validation failure is fatal.

Result of the full download: 40 of the 76 candidates hold at least one
off-lattice block (from 221 to about 86,000 values per object, always a
contiguous vertex range, i.e. whole rescaled tiles). They are listed with the
measured reason in `excluded_slides.tsv` and are no longer fetched. tcga_blca
dropped out entirely, and brca, cesc, luad and prad lost most candidates.
`slides.tsv` now pins only the 36 objects whose every x and y is an integer;
`download.sh` requires all 36 to pass (`MIN_ACCEPTED=36`), so the off-lattice
exclusion path now only guards against a changed source.

## Scripts

- `download.sh`: curl `-fL -C -` with `--speed-limit/--speed-time` and no
  `--max-time`, into `.part` files. It checks size and SHA-256, then runs
  `scripts/ann_dicom.py validate` on the complete object. It also fetches the
  pinned license index.
- `scripts/ann_dicom.py`: a pure-stdlib DICOM Part-10 walker (explicit VR LE
  only, so transfer syntax 1.2.840.10008.1.2.1; defined and undefined-length
  sequences and items, delimiters, reserved bytes). It checks:
  - SOP class 1.2.840.10008.5.1.4.1.1.91.1, Modality ANN, manufacturer and
    model `Stony Brook University` / `Pan-Cancer-Nuclei-Seg`
  - ContainerIdentifier and the referenced slide series UID against
    `slides.tsv`
  - coordinate type `2D` and exactly one annotation group (label, generation
    type, algorithm name, POLYGON); DoublePointCoordinatesData is rejected
  - the OF length is a whole number of pairs, and the OL count equals
    NumberOfAnnotations
  - offsets start at 1, are odd (they point at x), increase, stay in range,
    and give at least 3 vertices per polygon
  - every x and y is finite, an integer, and inside `[0, columns]` /
    `[0, rows]`

  `selftest` covers synthetic objects with defined and undefined-length
  sequences, plus ten rejection cases.
- `build.sh` → `scripts/build_x.py`: writes one
  `samples/<id>/pancancer_nuclei_polygon_vertex_x_f32/<slide>.bin` file per
  slide, the `index/<id>/samples.jsonl` index (min/max from the stored
  float32), and `filtered/<id>/ingest_stats.json`.
- `verify.sh` → `scripts/verify_x.py`: an independent element walker finds the
  coordinate block, re-reads the pairs with `struct`, and byte-compares the
  x half with each sample. It re-checks the lattice, range, finiteness,
  non-degeneracy (x span and distinct values, contour-like median step), the
  index fields and sha256, and the manifest totals.

## Width honesty

The values are integers stored as IEEE float32 because DICOM 2D ANN
coordinates exist only as OF (float32) or OD (float64). These are the source
bytes unchanged, not a widening done here. Values reach 187,999 px and
need up to 18 bits. The gate warns "every scanned float value is integral";
that is expected for this lattice class.

## Strict v2

A 3-slide pre-build at authoring time (brca, prad and read) scored
**STRONG**. On the full 36-slide build (`tools/autocollect/strict_v2.py gate`)
the verdict is again **STRONG**: own best_bf 9.67 (top op
`zl.divide_by_gcd`), production geomean 8.68, prod gap −10.7 %. The nearest
families are earthscope_pb_borehole_strain_counts_i32 (fdist 0.515, d_bf
0.087, c_top3 0.102) and its downstream OOD mirror (fdist 0.521); no clone,
no fill or interleave warning.
