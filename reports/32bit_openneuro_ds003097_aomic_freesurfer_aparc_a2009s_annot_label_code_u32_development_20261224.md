# AOMIC-ID1000 FreeSurfer Destrieux surface annotation label word uint32 development

## Outcome

Accepted `openneuro_ds003097_aomic_freesurfer_aparc_a2009s_annot_label_code_u32`.

The recipe collects the per-vertex Destrieux (aparc.a2009s) cortical parcellation that FreeSurfer 6.0.1 stores in `label/{lh,rh}.aparc.a2009s.annot`. There is one sample per hemisphere annotation file, for 200 evenly spaced AOMIC-ID1000 participants.

How it differs from the related accepted families:
- **`openneuro_ds003097_aomic_cortical_thickness_f32`**: same participants and meshes, but a different file (`surf/?h.thickness`) and a continuous float quantity.
- **`openneuro_ds002785_aomic_freesurfer_aparc_a2009s_aseg_labels_u16`**: a voxel label volume with FreeSurferColorLUT codes, from a different cohort (PIOP1).
- **This recipe**: a categorical label field on surface vertices, emitted as FreeSurfer's native packed-RGB annotation word.

## Source and rights

- Source: OpenNeuro public anonymous S3, `s3://openneuro.org/ds003097/derivatives/freesurfer/`. There are 928 `sub-NNNN` directories.
- License: CC0. `ds003097/dataset_description.json` (1,290 B, sha256 `077aaf2ad49e2c2681ed30bc21b743294885d135d7ced167526dec1abed43a95`) declares `"License": "CC0"`, Name AOMIC-ID1000, DOI 10.18112/openneuro.ds003097.v1.2.1.
- The same file is pinned by the accepted thickness recipe. The FreeSurfer derivatives are part of the same dataset.
- Safety: de-identified human MRI derivative, flagged `contains_sensitive_data = true` as in the earlier OpenNeuro recipes. Only atlas label words are emitted.

## Shape and conversion

- **File layout.** Each `.annot` file is:
  - a big-endian int32 `vtxct`;
  - `vtxct` (vno, label) int32 pairs;
  - a new-format colortable: tag 1, version -2, `Simple_surface_labels2008.txt`, 76 entries.
- **Checks.** Each file must be exactly `4 + 8n + 3200` bytes and vno must equal 0..n-1. Its colortable tail must match sha256 `d3082c86…`, which is identical in all 400 files. Every label must be non-negative and present in the file's own colortable.
- **Conversion.** The stored label word r+256g+65536b is written unchanged as little-endian uint32 in source vertex order. There is no remap to colortable indices, no narrowing and no resampling. The narrowest standard lossless width is 32 bits, because 92.6% of words exceed 65535.
- **Selection.**
  - Participants are taken at `floor(i*928/200)`, from sub-0001 to sub-0924, with 0 replacements.
  - Each one carries the exact build stamp `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`.
  - The full cohort would give about 1.05 GB, above the 1 GB cap.
- **Pinning.** 600 objects (400 annots and 200 stamps) are pinned by key, size and MD5 in `selection.tsv` (sha256 `54e5200d…`).

## Accepted output

- Participants: 200; primary samples: 400 (one series, `aomic_aparc_a2009s_annot_label_code_u32`)
- Primary values: 56,920,347
- Primary bytes: 227,681,388
- Sample length: min 108,686, median 140,810.5, max 191,104 vertices
- Distinct codes: 75 in every file; the colortable's Medial_wall entry is never used
- Value range: 0 to 16,399,385
- Label 0 share: 5.44%; largest modal share in any file: 6.69%
- Mean run length: 3.85
- Download: 456,657,266 bytes (400 annots, 200 stamps, dataset description)
- Strict v2: OK.
  - Own best depth-3 ratio 22.36 (`zl.delta_int`); production gap +6.59%.
  - Nearest family `tr_train:power_global_intensity` (fdist 0.307, d_bf 0.55, c_top3 0.82).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- **Verify.** `bash staging/<id>/verify.sh`: self-test OK, and all 400 samples were re-derived byte for byte from the pinned sources by the struct decoder. Counts match the manifest.
- **Local-only build.** `build.sh` calls only `fs_annot.py build` on `.data/downloads`; network I/O is only in `download.sh` and `discover.sh`.
- **Bytes.** I decoded 8 samples with my own struct code: sub-0001 lh/rh, 0130 rh, 0465 lh/rh, 0771 rh, 0924 lh/rh.
  - Each matched the big-endian label column of its source `.annot` exactly, with vno = range(n).
  - 75 codes per file. Distinct values per byte position: [23, 10, 14, 1], so the top byte is always 0 and the third byte carries information.
  - zlib compresses about 16x. Runs are short and follow vertex order. Nothing is degenerate or concatenated.
- **Rights.** I opened the downloaded `dataset_description.json` myself: License CC0, sha256 matches the pin. No credentials in any script.
- **Selection.** I re-derived the `floor(i*928/200)` rule and confirmed the participants are identical to the accepted thickness recipe's selection.
- **Novelty.**
  - `novelty.py --url` crashed on a malformed URL in another recipe ("Invalid IPv6 URL"), so I grepped the manifests instead. The only URL match is the thickness recipe, which uses a different file and quantity.
  - The term search (aparc.a2009s, .annot, destrieux, annot_label) found only the ds002785 u16 voxel family.
  - Nothing matched downstream, and `--list-width 32` shows no surface-annotation family.
  - Segmentation label maps already exist at 32 bits, including COCO panoptic's identical RGB-packed segment ids, so this is labelled `new_content_same_modality`.
- **Width precedent.** The accepted `coco_panoptic_segment_id_u32` already treats RGB-packed ids (R+256G+65536B) as u32. The ds002785 precedent narrowed a hollow int32 container to u16; that is not possible here because the codes need 24 bits.
