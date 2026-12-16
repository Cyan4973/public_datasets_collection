# OpenNeuro ds006926 (CC0, Complex Multi-Echo fMRI Dataset): Siemens Prisma CMRR Multiband EPI BOLD Phase Images (part-phase, echo-1, TR 1.8 s rest, 64x64x40x200), Native 12-bit UInt16 Phase Codes

- Candidate id: `openneuro_ds006926_mefmri_bold_phase_u16`
- Width: uint16
- Quantity: MR signal phase of gradient-echo EPI BOLD time series, kept as the native Siemens DICOM phase codes 0..4095 (dcm2niix uint16 with scl_slope 2, inter -4096 mapping to -pi..pi). The volumes are wrapped phase: smooth inside the head with 2-pi wraps, nearly uniform noise outside. First-volume stats: 4096 distinct values, entropy 11.88 bits, zlib 1.18.
- Source: https://openneuro.org/datasets/ds006926/versions/1.0.0
- Resources: https://s3.amazonaws.com/openneuro.org/ds006926/dataset_description.json, https://s3.amazonaws.com/openneuro.org/ds006926/sub-a01/func/sub-a01_task-rest_acq-tr1800_echo-1_part-phase_bold.nii.gz, https://s3.amazonaws.com/openneuro.org/ds006926/sub-a01/func/sub-a01_task-rest_acq-tr1800_echo-1_part-phase_bold.json
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds006926/dataset_description.json
- License quote: "Name": "Complex multi-echo fMRI dataset: New strategies in processing of multi-echo data", "License": "CC0" (Sci Data 13:320 (2026) Data Records: "All data are distributed under the Creative Commons CC0 license.")
- Natural record: One complete 4D phase BOLD run (NIfTI-1 .nii.gz, 64x64x40x200 = 32.8M uint16 values, 65.5 MB). Scanner A (sub-a*, Siemens Prisma, 64-ch head coil), task-rest, acq-tr1800, echo-1 only, one run per subject.
- Estimated samples: 13
- Estimated primary values: 426,000,000
- Estimated download bytes: 730,000,000
- Estimated primary bytes: 852,000,000
- Decode path: gzip (zlib wbits=31) to a NIfTI-1 header of 352 bytes (datatype 512 = uint16, bitpix 16, vox_offset 352, dims checked [4,64,64,40,200]), then array('H') LE voxel data written unchanged as native codes. scl_slope/inter are recorded as metadata, not applied. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: mri_phase_image
- Instrument line: siemens_prisma_3t_cmrr_mb_epi
- Archive collection: openneuro
- Novelty evidence: novelty.py --url openneuro.org/datasets/ds006926: same host only (10 OpenNeuro recipes, none ds006926). Phase terms match only unrelated families (GNSS excess phase f64, InSAR unwrapped phase f32). mri_volume at 16 bits is openneuro_ds000030_fmri_bold_i16, i.e. magnitude BOLD. No MRI phase family exists at any width; wrapped-phase statistics (flat 12-bit histogram, 2-pi wraps) differ from magnitude. Suggested new measurement_type: mri_phase_image.
- Homogeneity: One scanner (sub-a, Prisma), one sequence (cmrr_mbep2d_bold MB2, 64x64, 40 slices), one TR (1.8 s), one task (rest), echo-1 only. All three echoes and the TR 0.8 s runs are deliberately excluded to avoid redundant siblings and mixed regimes. Scanner B (sub-b*) is excluded.
- Risks: Highest gate risk of the three. The material is near-uniform 12-bit codes (entropy 11.9 of 12 bits, zlib 1.18), and near-incompressible 16-bit families have been rejected as clones before (Juno RSR to hyg_star_absolute_mag at 1.12). The flat histogram and 12-bit lattice may separate it in fdist, but this is unverified. Only 13 run-level samples (41 available; ~65 MB each). Human data, but defaced and de-identified CC0 BIDS. Rank below the other two.
- Probe evidence: S3 listing: 3,071 part-phase NIfTI objects (169.5 GB). 41 sub-a rest tr1800 echo-1 phase runs, about 55.8 MB gz each. Header range GETs for sub-a01 and sub-a20: dims (4,64,64,40,200), datatype 512, bitpix 16, scl 2.0/-4096. Sidecar JSON: Siemens Prisma, ImageType includes PHASE, dcm2niix v1.0.20241211. A partial decode of the first volume of a VOB run gave 4096 distinct values in 0..4095, entropy 11.88 bits, zlib-9 1.177. dataset_description.json says License CC0.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_010704_832322.jsonl`).
