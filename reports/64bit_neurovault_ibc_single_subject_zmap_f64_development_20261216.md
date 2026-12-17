# NeuroVault IBC single-subject fMRI GLM Z-map float64 development

## Outcome

Accepted `neurovault_ibc_single_subject_zmap_f64`. It holds 50 complete single-subject first-level GLM Z-statistic maps from NeuroVault collection 6618 (Individual Brain Charting dataset extension, second release; Pinho et al. 2020, Scientific Data, doi:10.1038/s41597-020-00670-4).

This is the corpus's first fMRI statistical-map family and its first 64-bit MRI-grid volume. The accepted MRI families are raw or derived acquisitions at 8/16/32 bits: `openneuro_ds000030_fmri_bold_i16`, `openneuro_ds000030_t1w_mri_f32`, `openneuro_ds003097_aomic_dti_tensor_f32` and `openneuro_ds002345_narratives_freesurfer_t1_mgz_u8`. This recipe instead keeps the voxelwise Z statistic that nilearn computes and writes natively in float64.

Novelty kind: new source (NeuroVault/IBC), and a new quantity within the MRI domain.

## Source and rights

- Source: NeuroVault collection 6618 (owner bthirion, public, 9,532 images, all `Z map` / `single-subject`). The full dataset is linked as OpenNeuro ds000244.
- Objects: 50 `.nii.gz` media files under `https://neurovault.org/media/images/6618/`, keyed by API id in `selection.tsv`, with their exact API `file_size`s pinned.
- Compressed bytes: 152,829,169.
- License: CC0 1.0. NeuroVault FAQ item 13 says: "All data in NeuroVault (with exclusion of private collections) is distributed under CC0 license." The collection record shows `private: false`. `download.sh` re-fetches the FAQ and fails if the clause disappears.
- SHA-256 hashes are recorded at download in `checksums.tsv` and re-checked by build and verify. Upstream publishes no hashes.

## Shape and conversion

One natural record is one NIfTI-1 single-file image: one subject, one session/run, one task contrast.

- Header gates: little-endian `sizeof_hdr` 348, magic `n+1`, dim (3,105,127,105), datatype/bitpix 64/64, 1.5 mm voxels, `vox_offset` 352, `scl_slope` in {0,1}, `scl_inter` 0, no extensions, descrip starting with `stat of contrast`.
- Conversion: the 11,201,400 voxel bytes are copied verbatim in stored x-fastest order. There is no masking, cropping, rescaling or width change.
- Selection: only per-session (`dir-ap`/`dir-pa`) maps are used. The 2,052 fixed-effects maps pooled across sessions (`ffx`) are excluded.
- Selection is deterministic (`scripts/select_maps.py`, reproduced by `discover.sh`): 2 maps per task for all 25 tasks, from distinct subjects in a global round-robin, with distinct canonical contrasts (run prefix dropped, sign flips merged), lowest API id per bucket.
- The voxels outside the brain mask are exact 0.0. The mask is identical in all 50 maps (1,028,358 of 1,400,175 voxels, 73.4%) because IBC uses one analysis mask.

## Accepted output

- Primary samples: 50 (13 subjects, 25 tasks, 50 distinct contrasts)
- Values per sample: 1,400,175 (11,201,400 bytes)
- Primary values: 70,008,750
- Primary bytes: 560,070,000
- Zero fraction: 0.734450 in every map
- zlib-6 ratio per map: 3.739 to 3.793 (median 3.757)
- Global Z range: -13.7373 to 17.9917
- Distinct values per map: 369,067 to 371,818
- Aggregate sample SHA-256 of SHA-256s: `15f6772490082df7d4e37a9d3b18c54ac81d949e9293cdb55f8279bb6b636cd9`
- Strict v2: STRONG. best_bf 2.77 with `zl.sparse_num` as the top operation. Nearest family is `tr_ood:ground_irradiance_f64` at fdist 1.14 (d_bf 0.09, not a clone). Model gap -1.11%.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-run by the judge; it passed in about 11 s with a byte-for-byte re-decode of all 50 maps against their samples.
- `build.sh`: reads only local downloads plus `checksums.tsv`.
- Headers: read with `struct` from three gz sources; every field matches the gates above.
- Value distributions (7 samples): in-mask SD 1.28 to 1.74, means -0.90 to +0.11, 1.9 to 8.8% of voxels with |z|>3.09. This matches real Z statistics.
- Width honesty: 0 of about 2.6M nonzero voxels are float32-exact.
- No coarse-grid copy: neighbour equality along x and y is at most 0.7%.
- Constant patches: some maps contain one constant patch of about 2,750 voxels; this is natural and minor.
- Near-duplicates: pairwise Pearson r over 53k in-mask voxels for all 1,225 pairs gives max 0.362 and median 0.049. There are no duplicates or sign flips.
- Rights: the judge opened the NeuroVault FAQ (live and in the downloaded copy) and the collection record. There are no credentials in the scripts and no personal fields in the output.
- Novelty: `novelty.py` was run with URL, terms, type, instrument and archive. Because the repo tool raises ValueError on a malformed URL somewhere in the corpus, the judge used a `/tmp` copy that catches it. Only self-matches were found. The downstream le-u64 directory has no neuroimaging family.
- Caveat: hashes are recorded at download rather than pinned in the recipe. The sizes are pinned exactly and the maps pass semantic validation, and the upstream objects have been static since 2020.
