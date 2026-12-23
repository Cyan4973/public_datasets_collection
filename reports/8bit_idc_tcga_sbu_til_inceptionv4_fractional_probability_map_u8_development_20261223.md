# TCGA-SBU-TIL-Maps Inception-V4 2022 TIL probability map uint8 development

## Outcome

Accepted `idc_tcga_sbu_til_inceptionv4_fractional_probability_map_u8`. The recipe collects complete whole-slide tumour-infiltrating-lymphocyte (TIL) probability maps. They were produced by the Stony Brook (Saltz lab) "TIL Segmentation Inception-V4 2022" CNN on TCGA H&E diagnostic slides and published by NCI Imaging Data Commons as DICOM Segmentation (SegmentationType FRACTIONAL, SegmentationFractionalType PROBABILITY, MaximumFractionalValue 255).

This is the corpus's first AI-derived computational-pathology probability raster. The two closest local recipes measure different things:
- `idc_pancancer_nuclei_seg_ann_polygon_x_f32` (same archive) holds nucleus contour coordinates.
- `medmnist_pathmnist_images_u8` holds RGB histology tiles.

Other u8 probability rasters exist in the corpus (S2 snow probability, ECMWF/NBM exceedance probabilities, PATMOS-x cloud probability), but Strict v2 separates this family from all of them.

## Source and rights

- Source: NCI IDC analysis result `tcga_sbu_til_maps` (Zenodo DOI 10.5281/zenodo.16966285), served anonymously from the AWS Open Data bucket `idc-open-data` as `<crdc_series_uuid>/<crdc_instance_uuid>.dcm`.
- Population and identity check: the anonymous IDC v3 `/sql` API (`seg_index JOIN index`), paged at 5,000 rows, with the total checked against `COUNT(*)`.
- Pins: `sources.tsv` lists 1,936 objects, each with S3 key, exact size and plain-MD5 ETag. Its SHA-256 `87bd3962b63215f735c546c7ea201867d220d6d0c396e3d2fcdc4be0a1b87252` is enforced by `download.sh`.
- License: CC BY 4.0, from two sources:
  - The IDC `analysis_results_index` row gives license_url https://creativecommons.org/licenses/by/4.0/, and the IDC `index` reports CC BY 4.0 for every one of the 7,742 population series.
  - DataCite metadata for the Zenodo DOI gives rightsList `cc-by-4.0`, and says the record "contains the annotations harmonized into DICOM Segmentation representation".
- Citation: Bridge, Abousamra, Saltz et al. (2025), Zenodo; IDC (Fedorov et al., RadioGraphics 2023); Abousamra et al., Front. Oncol. 2022.

## Shape and conversion

Each natural record is one DICOM SEG instance per diagnostic slide: a single frame whose Rows × Columns equal the total pixel matrix, one pixel per 50 × 50 µm patch. A sample is the first Rows × Columns bytes of the top-level Pixel Data, copied verbatim as row-major uint8, where code v means probability v/255. The single even-length pad byte of odd-sized Pixel Data (ASCII `'0'`) is not a pixel and is dropped. Nothing is rescaled, thresholded, tiled, cropped or masked. Zero covers both no-TIL tissue and non-tissue background inside the bounding matrix; it is kept and reported per map in the index as `zero_fraction` and `top_value_share`.

Selection takes every 4th series, in `crdc_series_uuid` order, of the 7,742 FRACTIONAL Inception-V4 2022 maps with `series_size_MB >= 0.032`. The 192 smallest maps, down to 6 × 8 patches, are outside the population. The BINARY thresholded SEGs of the same CNN, the 2018-CNN BINARY maps and all other pathology SEGs are excluded by a fatal regime check. That check runs in download, build and verify, and covers transfer syntax, SOP class, FRACTIONAL/PROBABILITY/255, 8-bit, one frame, the pinned algorithm with one segment, PixelSpacing 0.05 mm, and Pixel Data length.

## Accepted output

- Download: 370,513,338 bytes (1,936 objects)
- Primary samples: 1,936; 23 TCGA collections (BRCA 269 … UVM 18); 1,901 patients
- Primary values: 348,775,751; primary bytes: 348,775,751
- Sample size: minimum 21,465, median 184,800, maximum 457,164 values
- Pooled code fractions: 0 = 59.26 %, 1 = 7.43 %, 255 = 0.30 %; all 256 codes present
- Per-map zero fraction: median 59.7 %, range 19.2–97.6 %; 188 maps have ≥ 80 % zeros, all of them background
- Distinct codes per map: minimum 80, median 256
- Strict v2: OK. Nearest neighbour `zenodo_livox_mid360_driving_reflectivity_u8` at fdist 0.359 (d_bf 0.131, c_top3 0.131). Best depth-3 ratio 3.62 via `zl.sparse_num`; transformer gap −2.37 %. There are no redundant series, sibling clones, or fill or interleave warnings.

## Judge checks

- `gate.py` passed with no warnings. I re-ran `verify.sh` and it passed: selftest 33 checks, byte-for-byte re-derivation of 1,936 samples, and the manifest totals.
- I extracted every sample independently, outside the recipe's parser, by searching for the `(7FE0,0010) OB` header and reading Rows/Cols from (0028,0010/0011). All 1,936 samples match byte for byte, Pixel Data ends every object, and pad bytes are always `'0'`.
- Spatial coherence: on 8 samples, horizontal and vertical neighbour correlations are comparable (0.29–0.69) and well above an offset-by-C+7 control. This confirms the row-major Rows × Cols orientation. An ASCII render shows a tissue silhouette with patchy TIL signal.
- The pooled histogram is smooth across all 256 codes, with no gaps and no even/odd bias, in a U shape typical of classifier probabilities. No widening or remap.
- Near-duplicates: the six maps sharing shape 428 × 889 come from different patients and agree on 5 % of non-zero pixels. The 27 multi-map patients have distinct shapes (different slides). Sample hashes are unique.
- Rights: I read the saved IDC license row and the population license and DOI columns, and queried DataCite for the Zenodo DOI myself, which gave CC BY 4.0. A credential grep over the scripts is empty, and build and verify make no network calls.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` found no collision. `--url` crashes ('Invalid IPv6 URL' on a stored URL), so I grepped the manifests by hand: the 4 other idc-open-data recipes are different collections and quantities.
- Cosmetic note: verify prints median 184,920 (upper-middle element) while build prints 184,800 (mean of the two middle elements). Only the floor check uses it.
