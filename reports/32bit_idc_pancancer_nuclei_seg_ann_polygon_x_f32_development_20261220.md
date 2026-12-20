# IDC Pan-Cancer-Nuclei-Seg DICOM ANN polygon vertex x (float32) development

## Outcome

Accepted `idc_pancancer_nuclei_seg_ann_polygon_x_f32`. It holds the column (x) coordinate of every vertex of every automatically segmented nucleus contour on 36 TCGA H&E diagnostic whole-slide images. The values are decoded from NCI Imaging Data Commons (IDC) Pan-Cancer-Nuclei-Seg-DICOM Microscopy Bulk Simple Annotations (ANN) objects and emitted as their native float32.

This is the first use of IDC as a source and the first histopathology contour-coordinate family. Polygon-vertex coordinate streams already exist in the corpus (Google Open Buildings f32, Natural Earth and GammaPlan RTSTRUCT f64, Protomaps i16), so the novelty is `new_source`, not a new modality. Strict v2 verdict: STRONG.

## Source and rights

- Source: the public AWS Open Data bucket `idc-open-data` (anonymous HTTPS). There is one `.dcm` object per ANN series under `<crdc_series_uuid>/`, and `slides.tsv` pins the key, size, SHA-256, S3 ETag, referenced SM series UID and matrix size of each.
- Download: 36 objects, 573,230,652 bytes, 3.4–24.7 MB each. A further 29,538 bytes is the license evidence `analysis_results_index.parquet` from idc-index-data 26.0.0, sha256 `e940008f2063537f93e1f3ca81b2a078601f210e4347d128123503bbd2443e7e`.
- License: CC BY 4.0. The pinned IDC parquet row `analysis_result_id = pan_cancer_nuclei_seg_dicom` (source_DOI 10.5281/zenodo.11099004) has `license_short_name = 'CC BY 4.0'` and `license_url = https://creativecommons.org/licenses/by/4.0/`.
- Upstream: the original Stony Brook segmentations (TCIA, doi:10.7937/TCIA.2019.4A4DKP9U) are listed by TCIA as CC BY 3.0, also permissive with attribution. Cite both DOIs.
- Safety: the samples hold only coordinates. The public, de-identified TCGA slide barcodes are used as file names.

## Shape and conversion

- Natural record: one ANN instance per slide, with one annotation group (`Nuclei`, AUTOMATIC, algorithm Pan-Cancer-Nuclei-Seg, POLYGON, 2D).
- Decoding: a pure-stdlib explicit-VR-LE element walker reads `PointCoordinatesData (0066,0016)` (OF) as little-endian float32 `[x0,y0,x1,y1,…]`. The even-index values are copied bit-exactly.
- Dropped: y (the symmetric sibling), the `LongPrimitivePointIndexList` offsets and the Area measurements. The offsets are cross-checked only: 1-based, odd, increasing, in range, at least 3 vertices per polygon.
- Fatal checks: identity (SOP class, Modality, Manufacturer/Model, ContainerIdentifier, referenced SM series UID); DoublePointCoordinatesData present; more than one group; non-POLYGON graphic type; any non-finite, non-integer or out-of-matrix coordinate.
- Lattice selection (homogeneity): only objects whose every coordinate is an integer pixel are kept, and only on base-resolution slides with 0.23 or 0.25 µm pixel spacing. 40 of the 76 probe-passing 3–25 MB candidates hold whole rescaled tiles on fractional lattices. They are excluded as whole objects and listed in `excluded_slides.tsv`; values are never filtered.
- Width: the values are 18-bit integer pixel positions stored as float32, the only DICOM encoding for 2D annotation coordinates besides float64. No re-encoding is done.

## Accepted output

| Quantity | Value |
|---|---|
| Series | `pancancer_nuclei_polygon_vertex_x_f32` (primary, float32 LE, ieee754) |
| Samples | 36 |
| Values | 69,706,874 |
| Bytes | 278,827,496 |
| Polygons | 1,902,285 |
| Sample size | 408,789 to 3,002,634 values, median 2,005,030 |
| x range | 1 to 187,999 px |

Samples per collection: brca 5, cesc 1, coad 9, gbm 1, luad 2, lusc 3, paad 1, prad 5, read 5, skcm 2, stad 2.

Strict v2 (measured by the driver):
- verdict STRONG, best_bf 9.67, top op `zl.divide_by_gcd`, production gap −10.68 %;
- nearest family `earthscope_pb_borehole_strain_counts_i32`: fdist 0.515, d_bf 0.087, c_top3 0.102, not a clone;
- no redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS. One warning ("every scanned float value is integral") was investigated; see Width.
- **Verify:** I ran `verify.sh` myself and it finished OK in 14 s. Its independent walker re-derived the x half and byte-compared all 36 samples, and the index sha/min/max and manifest totals matched. `build.sh` reads only local files.
- **Bytes:** I read all samples with `struct`.
  - Every value is a finite integer inside its slide's pixel matrix. There are 10.7k–71k distinct values per sample.
  - Consecutive steps: 0, +1 and −1 each about 19 %, ±2 about 4.5 %, and |step| > 5 only 4.8 %. These are genuine closed nucleus contours, with median 26–38 vertices per polygon in the 4 slides decoded.
  - Exact duplicate polygons are 0.2–0.4 % per slide, from source tile overlaps. No sample is duplicated or concatenated.
- **Width:** 10.9 % of values exceed 65535 (11 of 36 samples) and 2.9 % exceed 131071. Median order-0 entropy is 14.4 bits/value, and integers above 2048 do not round-trip through f16. This is unlike the rejected `lambda_wmap_uncal_tod_radiometer_counts_f32` (u16-range counts, 4–5 bits/value) and `openipf_powerlifting_attempt_kg_f32` (f16-recoverable). Any integer-honest alternative would also be 32-bit.
- **Rights:** I decoded the pinned parquet with the repository's `olmopq` reader and confirmed the CC BY 4.0 row for `pan_cancer_nuclei_seg_dicom`. The TCIA page for the original segmentations shows CC BY 3.0. Zenodo blocked direct fetches (HTTP 403), so the record page itself was not read.
- **Novelty:** `novelty.py --url` crashes with "Invalid IPv6 URL" on every URL (tool bug), so I grepped the manifests for `idc-open-data`: no other recipe matches. `--terms`, `--type`, `--instrument` and `--archive` found no prior family for this source, instrument or archive. `--vocabulary` shows polygon or mesh vertex families at f32, i16 and f64, hence `new_source`.
- **Scope:** README and manifest claims (36 slides, 11 collections, 1,902,285 polygons, x 1..187,999, median 2,005,030) match the realized output exactly.
