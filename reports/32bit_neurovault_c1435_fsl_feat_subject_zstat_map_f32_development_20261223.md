# NeuroVault collection 1435: FSL FEAT subject-level fMRI Z maps (float32), development

## Outcome

The judge accepted `neurovault_c1435_fsl_feat_subject_zstat_map_f32` on 2026-12-23.

The recipe collects every FSL FEAT subject-level GLM Z-statistic map in NeuroVault collection 1435, "OpenfMRI analyses: subject and group levels (NIDM-Results)". The collection holds Bowring, Maumet and Nichols's software-comparison re-analyses of OpenfMRI ds000005, ds000008, ds000011, ds000052, ds000107 and ds000114. Each sample is one subject and one task contrast, as native float32 voxels in native functional space.

It is the first fMRI statistical-map family at 32 bits. The 64-bit `neurovault_ibc_single_subject_zmap_f64` belongs to the same measurement type but differs on every other count: collection 6618, the nilearn generator, a 1.5 mm MNI grid and float64. This recipe is therefore new content in a known modality, not a width variant.

## Source and rights

- **Source:** NeuroVault media objects at `https://neurovault.org/media/images/1435/fsl_dsNNN_sub-NN.nidm/ZStatistic[_T00k].nii.gz`. The collection was added on 2016-06-06 and last modified on 2016-06-15.
- **Pinning:** `selection.tsv` pins all 191 objects by API id, https URL and API file_size. The 191 files total 35,105,293 gz bytes. The sha256 of each file is recorded at download and re-checked by build and verify.
- **License:** CC0 1.0. NeuroVault FAQ item 13 reads: "All data in NeuroVault (with exclusion of private collections) is distributed under CC0 license." The collection record shows `private=false` and owner AlexBowring. `download.sh` re-checks the clause and the record before fetching any map.
- **Citation:** Bowring, Maumet, Nichols (2019), Human Brain Mapping 40(11):3362-3384.
- **Personal data:** none. The maps are voxelwise statistics of deidentified OpenfMRI volunteers, labeled only by pseudonymous sub-NN.

## Shape and conversion

The natural record is one NeuroVault image: a gzipped single-file NIfTI-1 Z map for one subject and one contrast.

The public API lists 521 images: 191+9 FSL ZStatistic, 191+9 FSL TStatistic and 121 SPM TStatistic. The collection page claims 763, but only 521 are reachable. The recipe keeps the 191 subject-level FSL Z maps and excludes three groups:
- the 9 group maps, which sit on the MNI 91x109x91 grid (a different space);
- the 200 FSL TStatistic files, which are T siblings of the same contrasts;
- the 121 SPM T maps, which come from a different generator and use a NaN background.

Decoding uses only the standard library:
1. gzip-decompress the file.
2. Check the header with struct: sizeof_hdr 348, magic n+1, 3D, a 64x64xN grid, datatype 16 / bitpix 32, scl_slope 0 or 1, scl_inter 0, and an exact payload length.
3. Copy the voxel bytes after vox_offset (352 in every file) verbatim. They are already LE IEEE float32, in x-fastest order.

No rescaling, masking, cropping or resampling is applied. Out-of-mask voxels are exact 0.0 upstream and are preserved.

## Accepted output

| Measure | Value |
|---|---|
| Series | `fsl_subject_zstat_f32` (primary, native_numeric, float32 LE ieee754) |
| Samples | 191 |
| Values | 25,341,952 |
| Bytes | 101,367,808 |
| Values per sample | min 86,016, median 143,360, max 143,360 |
| Per study | ds107 96, ds008 28, ds011 28, ds005 16, ds052 13, ds114 10 |
| Contrasts | 9 distinct |
| Grids | 64x64x35 ×96, 64x64x30 ×56, 64x64x34 ×16, 64x64x21 ×13, 64x64x33 ×10 |
| Zero (out-of-mask) fraction | per-map 0.479-0.834, median 0.646, global 0.640 |
| Global value range | -14.1106 to +13.3545 |
| zlib-6 ratio | 2.01-6.06, median 2.94 |
| Duplicates dropped | none (exact or sign-flip) |
| Aggregate sample sha256-of-sha256s | `db16bb778a80f138e37408398506fd3600fa3456b7174ef96b983fd73a728f4e` |

Strict v2 measured breadth OK:
- best_bf 3.58, top op `zl.sparse_num`, gap +0.01%.
- Nearest family: `tr_ood:aomic_dti_wls_tensor_f32`, at fdist 0.214, d_bf 0.445 and c_top3 0.445, so not a clone.
- No redundant series, no sibling clones and no interleave warnings.
- One fill warning, mode_share 0.826, discussed below.

## Judge checks

- **gate.py:** passed with no warnings.
- **verify.sh:** I re-ran it and it passed: 191 samples, 25,341,952 values, 101,367,808 bytes, 0 duplicates dropped.
- **Local-only build:** `build.sh` reads only local files. Re-running `select_maps.py` on the downloaded listing reproduces `selection.tsv` byte for byte.
- **Selection completeness:** the listing composition confirms the selection is exactly the 191 subject-level FSL Z maps.
- **Bytes:** I decoded 14 samples across all 6 studies.
  - In-mask means run from -1.17 to +0.77, with SD 0.93-2.07 and p5/p95 about ±2.
  - The smallest |z| is about 1e-5, so there is no thresholding gap.
  - There is no -0.0 and no NaN or Inf.
  - All 256 low-mantissa bytes occur, so this is real float32 precision. Exponents range 108-130.
- **Headers:** all 191 are FSL5.0, datatype 16, vox_offset 352. intent_code is 1001 (ESTIMATE) rather than 5. The map_type "Z map", the filename and the distributions confirm Z.
- **Near-duplicates:**
  - All 76 T001/T002 subject pairs share their analysis mask, but their correlation runs from r = -0.61 to 0.71 (median 0.32), so they are distinct contrasts.
  - Eight random cross-subject ds107 pairs give r 0.03-0.23.
- **Rights:** the downloaded FAQ and the live FAQ both carry the CC0 clause. The live collection record shows `private=False`. The scripts contain no credentials.
- **Novelty:** `novelty.py` crashed on a malformed URL in another recipe, so I ran it through a wrapper under /tmp that tolerates bad URLs.
  - Related families: only the 64-bit IBC NeuroVault family and its downstream `ibc_zmap_f64`.
  - No same instrument line or archive collection, and fmri_statistical_map has no 32-bit member.
- **Fill warning:** the warning reflects the native brain-mask background.
  - Only 5 of 191 maps reach a zero fraction of 0.80 or more.
  - The 0.826 comes from the ds114 map that Strict v2 samples last of its 12.
  - The accepted IBC family precedent kept a 73.4% exact-zero background whole, and cropping would be local preparation.
- **Minor note:** the README voxel-size table lists ds008 as 3.125x3.125x5 mm, but some ds008 maps have 4 mm slices. This is descriptive only and does not affect the data.
