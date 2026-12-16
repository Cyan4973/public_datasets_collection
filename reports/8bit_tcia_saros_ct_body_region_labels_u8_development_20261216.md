# SAROS CT body-region segmentation labels uint8 development

## Outcome

Accepted `tcia_saros_ct_body_region_labels_u8`. Each sample is the manually corrected body-region label map from the annotated axial slices of one SAROS v2 CT case.

The family is new content in a known modality: segmentation label maps. Earlier 8-bit label-map families are:

- `msd_hippocampus_segmentation_labels_u8`: small 3-class MRI crops.
- `coco_panoptic_val2017_labels_u8`: natural-image panoptic ids.
- `bbbc038_nuclei_masks_u8`, `gooseex_alice_lidar_point_semantic_class_u8` and `janelia_hemibrain_tissue_type_mask_512nm_u8`.

SAROS differs from all of them: its 14 classes are nested anatomical regions on full 512×512 CT cross-sections. Strict v2 rates it STRONG. The nearest family is `tr_ood:dc_lidar_classification_u8`, at fdist 0.4625 and d_bf 1.87%, and it is not a clone. Best depth-3 ratio is 83.4× (`zl.tokenize_numeric`), with gap_pct 16.78.

## Source and rights

**Archive**
- Source: TCIA analysis result SAROS v2, DOI 10.25737/SZ96-ZG60.
- File: `SAROS-Collection-NIfTI-files-v2_03-70-2024.zip`.
- Size: 91,193,563 B.
- SHA-256: `b509ff70fa69673b0697dac711a92b0e04476780feadf089927a7c8fcd7037e5`.
- Central directory + EOCD SHA-256: `2a5af29f7a2ca8a34bb85899a109863ab2a7740e7faddd64bdc29485504ffa0a`.
- Every member's CRC-32 is checked on read.

**Metadata CSV**
- File: `Segmentation-Info_09-29-2023.csv`, 180,787 B, SHA-256 `66d93245…6a92e`.
- Used only for index metadata: collection, region and orientation.

**License: CC BY 4.0**
- The TCIA landing-page row for "SAROS Segmentations / NIfTI and ZIP" links the exact v2 zip and gives License "CC BY 4.0", with an href to creativecommons.org/licenses/by/4.0/.
- The Segmentation Information Spreadsheet row is the same.
- The page requires citation under the TCIA Data Usage Policy. The manifest carries the Koitka et al. 2023 TCIA citation and the 2024 Scientific Data citation.
- `download.sh` fails unless the saved page contains the license text, the CC link, the DOI and the v2 zip link.

**Excluded material**
- The source CT images have mixed or restricted licenses and are never downloaded.
- The legacy wiki v1 URL is not used.

## Shape and conversion

**Natural record.** One SAROS case `body-regions.nii.gz`: a NIfTI-1 volume of 512×512×N axial slices at 5 mm, N = 36-202.

**Annotation.** SAROS annotates every fifth slice, sometimes plus the last slice. Every other slice is filled entirely with the ignore label 255.

**Case selection.** Sort the 900 case ids and take index `floor(i*900/50)`, from case_000 to case_882. The result is 17 abdomen, 17 thorax and 16 whole-body cases from 14 TCIA collections.

**Decode.** The NIfTI-1 header is parsed by hand: sizeof_hdr 348, magic `n+1`, dim[0]=3, datatype 2 or 512 with matching bitpix, integral vox_offset, scl_slope 0 or 1 with inter 0, exact payload length.

**Narrowing.** Six selected v2 volumes are uint16. Every high byte is asserted zero, then the low byte is kept. This is lossless: v1 stored the same codes as uint8.

**Slice handling.**
- Slices that are entirely 255 are dropped. The build fails if a kept slice contains 255.
- Kept slices are written in native order (x fastest, then y, then annotated slice), with no reorientation.
- The 4 Pancreas-CT cases are LAI and stay natively flipped front-to-back.

**Exclusions.** The 6-class `body-parts.nii.gz` sibling is a different quantity and is excluded.

## Accepted output

- Primary samples: 50 (one per case)
- Primary values = bytes: 284,426,240
- Minimum sample: 2,097,152 values (8 slices)
- Median sample: 4,194,304 values (16 slices)
- Maximum sample: 11,010,048 values (42 slices)
- Label codes present: 0-7 and 9-13. Code 8 (breast implant) is absent from the selection.
- Background (0) share: 65.53% pooled; 41.8%-85.2% per case
- NIfTI datatypes in the selection: 44 uint8, 6 uint16
- Aggregate SHA-256 of the samples concatenated in index order: `d8a2e4840de922c861cbf5fae3776d9b3f0a2b35b793a1f63284de0ec66f2cca`

The local build and the independent re-derivation in verify both completed successfully against the pinned archive.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** the judge re-ran `verify.sh` and it passed. It reported 9 all-background annotated slices in 4 cases; they are kept as real annotations.
- **Archive hash:** the judge recomputed the zip's SHA-256, and it matches the pin and the download log.
- **License:** parsed the saved landing-page HTML. The license cell for the exact v2 zip row is "CC BY 4.0", with a link to the CC BY 4.0 legal page. No credentials appear in any script.
- **Bytes:**
  - Every sample holds codes 0-13 only, and all 50 SHA-256s are distinct.
  - In mid slices, neighbour equality is about 0.99 both horizontally and vertically, so the samples are genuine 2D masks stored x-fastest.
  - Body bounding boxes fall inside the frame.
- **Independent decode:** decoded uint16 case_306 and LAI case_054 with separate stdlib code. Both match the emitted samples byte for byte, and the uint16 maximum is 255.
- **Novelty:** `novelty.py --url` crashed on a malformed URL in another recipe's script, which is a tool bug. With a wrapper that tolerates bad URLs:
  - URL matches are only same-host TCIA image recipes, none of them label maps.
  - There are no SAROS or body-region hits in the registry or downstream.
  - Downstream u8 has no CT organ or region segmentation family.
- **Fill warning:** the warning is strict_v2's max share over 6 sampled files, from one whole-body case at about 82% background. Pooled background is 65.5%. It is accepted because background is the air around the body inside the CT field of view, which is part of the source.
