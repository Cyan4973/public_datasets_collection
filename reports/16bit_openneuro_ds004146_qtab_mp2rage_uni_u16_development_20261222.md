# QTAB MP2RAGE UNI uint16 development

## Outcome

Accepted `openneuro_ds004146_qtab_mp2rage_uni_u16`: one whole session-1 MP2RAGE UNI volume (bias-free T1-weighted ratio image) from each of 20 QTAB adolescent twin subjects, saved as native Siemens 12-bit codes in little-endian uint16.

No local recipe, draft, registry row, ledger entry or downstream family has an MP2RAGE UNI image at any width. The nearest local MRI families are:
- `openneuro_ds000030_t1w_mri_f32`: T1w magnitude, float32.
- `openneuro_ds002345_narratives_freesurfer_t1_mgz_u8`: FreeSurfer T1, uint8.
- `ixi_guys_philips15t_tof_mra_i16`: TOF MRA, int16.
- `openneuro_ds000030_fmri_bold_i16`: BOLD, int16.
- `openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16`: GRE phasediff, int16.

The UNI image is a different quantity. Its background is a ratio of noise to noise, so it spreads across the full 12-bit range. Ordinary magnitude MRI has a near-zero Rician background instead.

Novelty kind: `new_quantity`. Strict v2 verdict: STRONG (nearest `tr_ood:falcon_flim_fast_lifetime_u16`, fdist 0.478).

## Source and rights

- Source: OpenNeuro ds004146 v1.0.4, Queensland Twin Adolescent Brain (QTAB). Public anonymous S3 at `https://s3.amazonaws.com/openneuro.org/ds004146/`.
- License: CC0. The dataset-level `dataset_description.json` (3,869 bytes, sha256 `08a0a8ee25a9c90ce0a1a871c9c01799c55524a9a1a54e70b66abb1ec7be31fe`) says `"License": "CC0"`, DOI `10.18112/openneuro.ds004146.v1.0.4`. `download.sh` stops if the license or dataset name changes.
- Citation: Strike et al. (2023), *Scientific Data* 10, 195.
- Safety:
  - The providers defaced the structural images (documented in the dataset CHANGES file and visible in the bytes as a contiguous zero mask).
  - The recipe never accesses `participants.tsv` or the restricted Zenodo phenotype and zygosity data.
  - Flagged `contains_sensitive_data = true`, `contains_personal_data = false`, like the earlier accepted OpenNeuro and IXI MRI recipes.
- Pinned objects: 20 `sub-XXXX_ses-01_UNIT1.nii.gz` files plus 20 JSON sidecars, 537,729,554 bytes. Each is pinned by size and single-part ETag (MD5) in `selection.tsv`, and the file `selection.tsv` is itself sha256-pinned in `download.sh`.

## Shape and conversion

Natural record: one subject's ses-01 UNIT1 NIfTI-1 volume.
- Geometry: 192x300x320 voxels, 0.8 mm isotropic.
- Source encoding: float32 (datatype 16), slope 1, intercept 0, vox_offset 352.

Conversion:
1. gzip-decompress the file.
2. Parse the header and require the pinned geometry.
3. Read the 18,432,000 float32 voxels.
4. Require every value to be an exact integer from 0 to 4095. Build checks this with a float32 round trip. Verify checks it separately with a float32 bit-pattern subset test and a byte-for-byte comparison after widening the output back to float32.
5. Write each voxel as a uint16 in NIfTI order (x fastest).

Nothing is cropped, masked, resampled or reoriented.

Width: uint16 is the native width of the 12-bit DICOM codes. The float32 source was itself a widened form.

The NIfTI `descrip` field reads `5.0.11` (an FSL version). This suggests the providers' FSL defacing step wrote the final float32 file, not dcm2niix as the manifest states. The values are exact integers that use all 4096 codes, so they were neither interpolated nor rescaled.

Selection:
- 417 `sub-*` prefixes exist; 411 subjects are eligible.
- Excluded: 5 subjects with another x matrix size (208, 176 or 182), and 1 whose sidecar lacks ImageComments.
- Slots taken: `eligible[floor(i*411/20)]` for i = 0..19, giving sub-0001 to sub-0401.
- `discover.sh` rebuilds the selection from metadata only.

## Accepted output

| Item | Value |
|---|---|
| Primary series | `qtab_ses01_mp2rage_uni_u16` (uint16, little-endian) |
| Samples | 20 (one per subject) |
| Values | 368,640,000 (18,432,000 per sample) |
| Primary bytes | 737,280,000 (36,864,000 per sample) |
| Download | 537,729,554 bytes of pinned objects plus the 3,869-byte description |
| Code range | 0..4095, all 4096 codes in every volume |
| Zero fraction | 0.235–0.354 (defacing mask plus zero-filled borders) |
| Nonzero entropy | 11.69–11.82 bits |
| Whole-volume zlib-6 | 1.543 / 1.711 / 1.827 (min / median / max) |
| Protocol patch level | WIP 900C × 3, WIP 900D × 17; all other sidecar fields identical |

## Judge checks

- **Gate:** `gate.py` passes with no warnings. Primary: 368,640,000 values, 737,280,000 bytes, 20 samples, median 18,432,000 values.
- **verify.sh:** I re-ran it; it succeeded with 0 fill warnings. `build.sh` reads only local files.
- **Pins:**
  - The download log shows 40/40 objects fetched and MD5-checked.
  - The live S3 listing for sub-0233 matches the pinned size (25,040,028) and ETag (`3837218d…`).
  - The `dataset_description.json` sha256 matches the pin.
- **Header:** my own stdlib parse of sub-0233's source header matches the pinned geometry. Its first two float32 slices equal the emitted uint16 values exactly.
- **Value distributions** (sub-0001, 0233, 0401):
  - Every code 0..4095 is present, and nothing is above 4095.
  - The nonzero histogram is a smooth bell peaking around 1800–2100.
  - The top non-zero values each hold only about 0.03%.
- **Anatomy is real:**
  - An ASCII render of the mid-plane shows the head.
  - Median |dx| is 223 in tissue versus 796 in the background.
  - The zero region is a contiguous mask: 94.8% of zeros are in x-runs of 32 or more.
- **Homogeneity:** I diffed the sidecar fields across all 20 subjects. Only the WIP 900C/900D labels differ. The three 900C volumes have zlib ratios and entropies inside the 900D range.
- **Rights:** I opened the CC0 evidence and the CHANGES file (defacing) myself.
- **Novelty:**
  - `novelty.py --url` crashes on an unrelated corpus URL (Invalid IPv6). I grepped `datasets/`, `staging/`, the registry and the ledger instead: no ds004146 or MP2RAGE anywhere else.
  - `--terms`: no downstream hits.
  - `--type/--instrument/--archive`: 0 same type, 0 same instrument. The 7 same-archive hits are other OpenNeuro modalities.
  - The downstream le-u16 directory and `numeric_datasets/16bit` have no MRI families.
- **Strict v2:** STRONG. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Builder summary errors (do not affect the recipe):**
  - The quoted download total (537,737,935) does not match 537,729,554 + 3,869 = 537,733,423.
  - The manifest attributes the float32 encoding to dcm2niix rather than the FSL defacing step.
