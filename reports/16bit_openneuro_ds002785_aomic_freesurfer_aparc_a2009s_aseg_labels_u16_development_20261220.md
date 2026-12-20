# AOMIC-PIOP1 FreeSurfer aparc.a2009s+aseg label volumes uint16: development

## Outcome

`openneuro_ds002785_aomic_freesurfer_aparc_a2009s_aseg_labels_u16` is accepted. It holds whole-brain FreeSurfer 6.0.1 Destrieux (aparc.a2009s) cortical parcellation volumes merged with the automatic subcortical segmentation. The AOMIC authors published them with AOMIC-PIOP1 (OpenNeuro ds002785).

It is distinct from the accepted families nearest to it:

- `openneuro_ds002790_aomic_piop2_freesurfer_aseg_labels_u8` uses a different cohort (PIOP2) and a different file (`aseg.mgz`). Its codes are all below 256, so it is 8-bit.
- `openneuro_ds002785_aomic_freesurfer_white_faces_i32` comes from the same dataset, but it is a different file and a different quantity (mesh topology).

This recipe adds the 148 Destrieux gyral/sulcal codes (11101–11175 and 12101–12175). They need 16 bits and cover 39–44% of labeled voxels. It is the first brain parcellation at 16 bits, locally or downstream.

Novelty kind: new content in a known modality (`segmentation_label_map`).

## Source and rights

- Source: public anonymous S3 bucket `https://s3.amazonaws.com/openneuro.org/ds002785/derivatives/freesurfer/`. Objects date from 2020-07-20.
- License evidence: `ds002785/dataset_description.json`, 1,269 bytes, sha256 `45b7ee374f116c67bb5da58d43b574b80faff910ff860541ab04f97ffd181dbd`.
  - It contains `"Name": "AOMIC-PIOP1"`, `"License": "CC0"` and DOI 10.18112/openneuro.ds002785.v2.0.0.
  - `derivatives/freesurfer` belongs to the same snapshot. The accepted white_faces_i32 recipe relies on the same basis.
  - `download.sh` stops if License or Name changes.
- Build homogeneity: every selected subject carries the exact stamp `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`.
- Safety: this is a human MRI derivative, flagged sensitive per the OpenNeuro precedent.
  - Only anatomical label codes are emitted: no intensities, no face.
  - The MGH tag block (processing paths, command history) is discarded.
  - No participant metadata is downloaded.

## Shape and conversion

- Natural record: one subject's complete `mri/aparc.a2009s+aseg.mgz`, which is 256×256×256 = 16,777,216 voxels.
- Selection: 24 evenly spaced subjects, every 9th of the 216 eligible (sub-0001 … sub-0208).
  - They are pinned in `selection.tsv` by key, size and MD5 ETag.
  - All 216 were eligible. None was skipped or substituted.
- Conversion steps:
  1. Gunzip the file.
  2. Assert the header: v1, 256^3, 1 frame, type 1 MRI_INT, goodRAS 1, 1.0 mm.
  3. Read the big-endian int32 label block that starts at byte 284.
  4. Assert every value is in 0..65535 and in the vocabulary.
  5. Write LE uint16 in stored order (x fastest).
- Codes are emitted unchanged: no remap, crop or mask.
- The int32 container is a hollow 32-bit stream, so uint16 is the narrowest lossless width.
- Sibling volumes (`aparc+aseg`, DKT, `wmparc`) are excluded as clones of the same regime.

## Accepted output

- Primary samples: 24, each 33,554,432 bytes (16,777,216 values)
- Primary values: 402,653,184
- Primary bytes: 805,306,368
- Download: 48 objects, 10,615,551 bytes
- Value range: 0–12,175 (max 12,175 in every volume)
- Distinct labels per volume: 192–193. The union across volumes is 195.
- Destrieux parcels: 74 per hemisphere in every volume
- Voxels above 255: 2.56–3.64% of all voxels, which is 38.8–44.1% of labeled voxels
- Zero (unlabeled) fraction: 0.916–0.939, mean 0.929. This is the expected fill warning for an uncropped natural volume.
- Labeled voxels per volume: 1,022,747–1,404,669
- Aggregate SHA-256 of the samples concatenated in index order: `0b97ab7bd31407583f622d25aa0df990ff785bb504b074ee66f673b1c28ca586`
- Strict v2: STRONG
  - Nearest family: `aswf_openexr_alpha_half_f16`, at fdist 0.602, d_bf 1.40 and c_top3 1.53
  - best_bf 77.3, top op `zl.delta_int`
  - gap −13.3%
  - No redundant series, sibling clones or interleave warnings

## Judge checks

- **Gate.** I ran `python3 tools/autocollect/gate.py staging/<id>` myself: PASS, no warnings.
- **Verify.** I ran `bash verify.sh` myself: OK, 24 samples / 805,306,368 bytes.
  - The build and verify decoders are independent and agree byte for byte.
  - Index statistics are recomputed from the stored uint16 values.
  - `build.sh` and `verify.sh` read only local files under `.data/downloads`.
- **Independent decode.** For sub-0001, sub-0100 and sub-0208 I wrote my own `struct.unpack('>i')` decode of the gunzipped MGZ. It matches the stored `'<H'` samples for all 16.7M voxels each. The 14,894-byte tag tail is excluded.
- **Distribution.** Values split into zero (~93%), aseg codes (3.7–4.6%) and Destrieux codes (~2.6–3.6%). Bounding boxes are brain-shaped, and mean run lengths are 61–75 voxels. The data is real, structured and not degenerate.
- **Near-duplicates.** None: labeled voxels agree only 27–41% across subject pairs, and all 24 sha256 are distinct.
- **License.** I read the downloaded `dataset_description.json` (sha matches the pin): CC0, AOMIC-PIOP1. No credentials appear in any script.
- **Novelty.**
  - `novelty.py --terms` finds no aparc/Destrieux match in recipes, registry, ledger or downstream.
  - The 16-bit downstream list has no brain parcellation.
  - `--type segmentation_label_map` lists only the bia_sbiad962 and zenodo_vacv families at 16 bits.
  - `novelty.py --url` crashed on a malformed URL in another recipe ('Invalid IPv6 URL'), so I grepped the manifests by hand instead. The only matches were the two FreeSurfer families named above.
- **Fill warning.** Justified by the uncropped natural conformed volume (collect-not-prepare). The accepted ds002790 aseg u8 recipe has the same justification.
- **Volume.** Each record is 33.5 MB, so 24 records come to about 80% of the 1 GB cap (the cap allows at most 29). That is well above the downstream need of about 100 MB, from a lean 10.6 MB download.
