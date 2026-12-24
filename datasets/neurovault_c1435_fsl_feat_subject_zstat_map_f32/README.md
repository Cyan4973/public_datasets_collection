# NeuroVault collection 1435: FSL FEAT subject-level fMRI Z maps (float32)

This recipe collects all 191 subject-level Z-statistic maps that FSL FEAT produced in the
Bowring/Maumet/Nichols software-comparison re-analyses of six OpenfMRI studies. They were
published as NIDM-Results packs in NeuroVault collection 1435 ("OpenfMRI analyses: subject and
group levels (NIDM-Results)"). Each sample is one map, meaning one subject and one contrast.
The map's native little-endian float32 voxels are written unchanged, in stored x-fastest order.

- License: CC0 1.0. NeuroVault FAQ item 13 reads "All data in NeuroVault (with exclusion of
  private collections) is distributed under CC0 license." Collection 1435 is public.
  `download.sh` re-checks both points.
- Source objects: `https://neurovault.org/media/images/1435/fsl_dsNNN_sub-NN.nidm/ZStatistic[_T00k].nii.gz`,
  pinned in `selection.tsv` by API id, file size and https URL. The API itself returns http:// URLs.

## Scope (pinned at authoring, 2026-12-23)

| study | maps | grid | voxel size (mm) | contrasts |
|---|---|---|---|---|
| ds107 | 96 | 64x64x35 | 3x3x3 | objects vs scrambled, words vs consonants (T001/T002) |
| ds008 | 28 | 64x64x30 (18), 64x64x33 (10) | 3.125x3.125x5 | succstop vs go, unsucc vs succ stop |
| ds011 | 28 | 64x64x30 | 3.125x3.125x5 | tone counting vs baseline, tone counting probe vs baseline |
| ds005 | 16 | 64x64x34 | 3.125x3.125x4 | neg_loss_param |
| ds052 | 13 | 64x64x21 | 3.125x3.125x6 | positive vs negative |
| ds114 | 10 | 64x64x30 | 4x4x4 | overtwordrep vs baseline |

This comes to 191 maps and 25,341,952 float32 values, or 101,367,808 primary bytes, with a median
of 143,360 values per map. The download is 35,105,293 gz bytes plus about 0.9 MB of metadata.

The following are excluded on purpose:
- The 9 group-level FSL maps. They sit on the MNI 91x109x91 grid, which is a different space and
  a different record kind.
- All 200 FSL `TStatistic*` files. They are the T form of the same contrasts, so keeping them
  would add near-sibling copies.
- All 121 SPM `TStatistic` maps. They come from a different generator, use a NaN background and
  hold T rather than Z.

## Decode

The decoder (`scripts/nv_zstat.py`) uses only the standard library. Each map is decompressed with
gzip, and its NIfTI-1 header is checked: sizeof_hdr is little-endian 348, the magic is `n+1`, the
volume is 3D, the grid is 64x64xN, datatype is 16 and bitpix is 32, vox_offset is read from the
header, scl_slope is 0 or 1 and scl_inter is 0. The payload is then rejected if it contains NaN
or Inf values, lacks both signs, is less than 5% nonzero, or has fewer than 5,000 distinct
values. `selftest` exercises all of these rejections on synthetic NIfTI files. It also covers a
header-declared vox_offset with an extension block and sign-flip duplicate detection. Exact or
sign-flipped duplicate maps are dropped, keeping the lowest API id. None was expected.

## Probe evidence

12 maps (2 per study) were decoded during authoring. Zero fractions ranged from 0.59 to 0.83,
and values from -13.6 to +10.7. Each map had 20k-59k distinct values, and zlib-6 compressed them
2.5-6.1x. All were FSL5.0 float32 with vox_offset 352.

An early Strict v2 gate on those 12 maps returned **OK** (redundant=false), with best_bf 4.04
and top op `zl.sparse_num`. The nearest families were:
- `tr_ood:aomic_dti_wls_tensor_f32`: fdist 0.32, d_bf 0.33, c_top3 0.33.
- `openneuro_ds003097_aomic_dti_tensor_f32`: fdist 0.40.

## Full build (2026-12-23)

The full build produced 191 samples, 25,341,952 values and 101,367,808 bytes. No duplicate was
dropped. The per-study counts are ds107 96, ds008 28, ds011 28, ds005 16, ds052 13 and ds114 10.
Zero (out-of-mask) fractions ranged from 0.48 to 0.83, with a median of 0.65. zlib-6 ratios ranged
from 2.0 to 6.1, with a median of 2.9. The global value range is -14.11 to +13.35.

The full Strict v2 gate returned **OK** (redundant=false), with best_bf 3.58, top op
`zl.sparse_num` and gap +0.01%. The nearest families were:
- `tr_ood:aomic_dti_wls_tensor_f32`: fdist 0.21, d_bf 0.45.
- local `openneuro_ds003097_aomic_dti_tensor_f32`: fdist 0.36.

The gate also raised a fill warning, mode_share 0.83, because the out-of-mask voxels are exactly
0.0. That background is part of the native NIfTI volume, so the volumes are kept whole and are not
cropped.

## Files

- `selection.tsv`: the pinned 191 maps (api_id, study, subject, stat_file, contrast, file_size, url).
- `discover.sh`: re-derives `selection.tsv` from the live API listing.
- `download.sh`: fetches the license page, collection record and listing, then the maps. Each map
  is fetched sequentially and resumably, validated, and has its sha256 recorded in `checksums.tsv`.
- `build.sh` / `verify.sh`: decode and emit, then independently re-derive and check.
