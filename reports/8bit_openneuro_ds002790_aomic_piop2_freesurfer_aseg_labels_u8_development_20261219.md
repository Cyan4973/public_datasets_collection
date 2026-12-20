# AOMIC-PIOP2 FreeSurfer aseg label volumes uint8 development

## Outcome

Accepted `openneuro_ds002790_aomic_piop2_freesurfer_aseg_labels_u8`: FreeSurfer 6.0.1 `mri/aseg.mgz` whole-brain anatomical segmentation volumes. The AOMIC authors published them in the derivatives of OpenNeuro ds002790 (AOMIC-PIOP2). The recipe emits one whole 256^3 label volume per subject for 46 subjects.

This is the first FreeSurfer anatomical label volume in the corpus, local or downstream. Related accepted families carry different quantities:

- `openneuro_ds002345_narratives_freesurfer_t1_mgz_u8`: T1 intensity volumes.
- `openneuro_ds002785_aomic_freesurfer_white_faces_i32`: surface mesh topology.
- `openneuro_ds003097_aomic_cortical_thickness_f32`: per-vertex thickness.
- `msd_hippocampus_segmentation_labels_u8`: 3-label hippocampus crops.
- `tcia_saros_ct_body_region_labels_u8`: CT body-region labels.

Novelty kind: new content in a known modality (8-bit segmentation label maps).

## Source and rights

- Bucket: public anonymous S3 `https://s3.amazonaws.com/openneuro.org/ds002790/derivatives/freesurfer/`. It holds 226 `sub-NNNN` recon-all directories plus `fsaverage` and `fsaverage5`, which are skipped.
- `ds002790/dataset_description.json`, sha256 `aa2777dd86b7d3e6887b7aa864ac404910daa813fb35751aeebdd4e45d11abc7`, contains `"Name": "AOMIC-PIOP2"`, `"License": "CC0"` and DatasetDOI `10.18112/openneuro.ds002790.v2.0.0`.
- The upstream `CHANGES` file records 2.0.0 (2020-07-21) as "Upload derivatives". The FreeSurfer outputs are therefore part of the CC0 v2.0.0 snapshot. No derivative-level license exists under `derivatives/`.
- `download.sh` stops if the license or the dataset name changes.
- Citation: Snoek et al. (2021), Scientific Data 8:85. Segmentation method: Fischl et al. (2002), Neuron 33:341-355.
- Safety: de-identified human-subject derivative, flagged `contains_sensitive_data = true` per the ds000030, ds002785 and ds003097 precedent.
  - Only in-brain label codes are emitted.
  - The MGH tag block (processing paths, command history) is discarded.
  - Participant tables, demographics and raw images are never downloaded.

## Shape and conversion

Each natural record is one subject's complete `aseg.mgz` on FreeSurfer's 256x256x256 1 mm conformed grid (LIA orientation). The volume is emitted whole in stored MGH order (x fastest), with no crop or mask.

Conversion steps:

1. Decompress the gzip stream.
2. Parse the 284-byte big-endian header and require version 1, 256^3, 1 frame, type 1 (MRI_INT), goodRAS 1 and 1.0 mm voxels.
3. Read 4·256^3 big-endian int32 voxels.
4. Assert that every value is in 0..255 and in the FreeSurfer aseg vocabulary (0, 2, 3, 41, 42 plus the ASegStatsLUT structure codes).
5. Narrow each value losslessly to one uint8.

Codes are not remapped. Two independent decoders check the narrowing:

- `build`: range-checked `array('B')`.
- `verify`: streaming zlib, plus proof that the three high byte planes are all zero.

This follows the SAROS uint16 to uint8 label-narrowing precedent. Keeping the int32 container would give a hollow 32-bit family of small codes.

Selection is every 5th of the 226 eligible subjects in sorted order (sub-0001, sub-0006, ..., sub-0226). A subject is eligible when it has:

- an MD5 ETag on `aseg.mgz`;
- `recon-all.done` present and no `recon-all.error`;
- the exact build stamp `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`;
- a conformed MRI_INT header.

All 226 were eligible. The full set would be 3.8 GB; the 1 GB cap allows at most 59.

## Accepted output

| Item | Value |
|---|---|
| Series | `piop2_freesurfer_aseg_label_u8` (primary, native_numeric, uint8) |
| Samples | 46 |
| Bytes per sample | 16,777,216 |
| Primary values / bytes | 771,751,936 |
| Download | 92 pinned objects (46 aseg.mgz + 46 build stamps), 15,744,733 bytes; `selection.tsv` sha256 `42fb44ec7a0721f881fd1b0ff7bba1dc0784137107731ff7a3ea373376792fb0` |
| Distinct labels per volume | 43 (2 volumes), 44 (42), 45 (2) |
| Label union | 45 codes: 0, 2, 3, 4, 5, 7, 8, 10-18, 24, 26, 28, 30, 31, 41-44, 46, 47, 49-54, 58, 60, 62, 63, 72, 77, 85, 251-255 |
| Zero (unlabeled) fraction | min 0.911449, max 0.94337, mean 0.928783 |
| Strict v2 | STRONG; best_bf 50.84 (top op `zl.delta_int`), gap_pct -20.46, nearest `local:household_power_uci:power_kitchen` fdist 0.671; no redundant series, sibling clones or interleave warnings |

Fill warning: one value at 80% or more appears in all 46 volumes, and it is expected. 0 is FreeSurfer's "Unknown" class outside the brain on the native conformed cube. The whole volume is the natural record and is kept uncropped (collect-not-prepare). Each volume still holds about 1.2M labeled voxels across 43-45 structure classes.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` PASS, no warnings.
- **Verify:** re-ran `bash verify.sh`. It passed ("verify ok samples=46 values=771751936", 31 s). `build.sh` reads only local `.data/downloads`, and no script holds credentials.
- **Independent decode:** decoded sub-0101's `aseg.mgz` with `struct` (`>7ih3f9f3f` header, `>16777216i` body).
  - Header: v1 / 256^3 / 1 frame / type 1 / goodRAS 1 / 1.0 mm, dircos LIA.
  - Body: values 0..255, identical to the emitted sample.
- **Anatomy:** centroids in sub-0001 match the expected anatomy:

  | Labels | Centroid | Reading |
  |---|---|---|
  | Left WM (2) / Right WM (41) | x = 156 / 100 | x points Left |
  | Brainstem (16) | y = 176 | inferior |
  | Cerebellum (8 / 47) | y ≈ 187, z ≈ 88 | inferior and posterior |
  | CC_Posterior (251) / CC_Anterior (255) | z = 107 / 166 | posterior / anterior |

  This confirms the decode and the x-fastest axis order.
- **Near-duplicates:** across all 1,035 subject pairs (37-voxel stride), agreement on the labeled union was at most 0.53, median 0.38. No near-duplicates; `verify` also rejects identical sha256.
- **Subject IDs in the tag block:** each file's MGH tag block names a talairach path with a different sub-ID. For all 46 selected volumes these are distinct old IDs (up to sub-0238), consistent with AOMIC's anonymization renumbering rather than duplication. The block is not emitted.
- **Rights:** read the local and live `dataset_description.json` (CC0, pinned sha256), the live `CHANGES` file ("Upload derivatives" in 2.0.0) and the S3 listing of `ds002790/derivatives/` (no overriding license). Upstream sub-0001 still matches its pinned size and MD5 (356,598 B, `357aaee2...`).
- **Novelty:** `novelty.py --url` crashed with "Invalid IPv6 URL" on a malformed URL in another recipe; I ran it through a wrapper that skips bad URLs.
  - URL and terms (ds002790, piop2, aseg): no prior use. The only 'aseg' hits are the unrelated ASEG-GDF2 airborne-EM format.
  - Downstream 'freesurfer' hits carry different quantities: T1 intensity, cortical thickness, mesh faces.
  - `--type segmentation_label_map`: 12 families, none a whole-brain MRI aseg. Same instrument_line and archive_collection: 0.
- **Claims:** the realized label counts (43-45 per volume, 45-code union) match the corrected manifest and README. The card's "44 codes" text is probe-only and is not part of the recipe.
