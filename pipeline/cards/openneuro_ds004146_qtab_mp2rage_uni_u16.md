# Queensland Twin Adolescent Brain (QTAB, OpenNeuro ds004146, CC0): Siemens Prisma-fit 3T MP2RAGE 'UNI' Uniform-Denominator T1-Weighted Ratio Volumes (sub-*_ses-01_UNIT1.nii.gz, MP2RAGE_wip900C_VE11C, 0.8 mm isotropic, 192x300x320), Native 12-Bit Scanner Codes 0..4095 (stored by dcm2niix as integer-valued float32, emitted exactly as UInt16), Salt-and-Pepper Uniform-Noise Background plus Defaced Zero Region, One Subject Volume per Sample

- Candidate id: `openneuro_ds004146_qtab_mp2rage_uni_u16`
- Width: uint16
- Quantity: MP2RAGE UNI image intensity: the scanner-computed bias-free ratio S1*S2/(S1^2+S2^2) of the two inversion-time images, mapped by the Siemens recon to integer codes 0..4095. Tissue is smooth T1-weighted contrast; the air background is the ratio of noise over noise, so it is close to uniformly random over the whole 12-bit range; defaced/zero-filled voxels are exact 0
- Source: https://openneuro.org/datasets/ds004146
- Resources: https://s3.amazonaws.com/openneuro.org/ds004146/dataset_description.json, https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds004146/sub-0001/, https://s3.amazonaws.com/openneuro.org/ds004146/sub-0001/ses-01/anat/sub-0001_ses-01_UNIT1.nii.gz, https://s3.amazonaws.com/openneuro.org/ds004146/sub-0001/ses-01/anat/sub-0001_ses-01_UNIT1.json
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds004146/dataset_description.json
- License quote: "Name": "Queensland Twin Adolescent Brain (QTAB)" ... "License": "CC0" (dataset_description.json, DatasetDOI doi:10.18112/openneuro.ds004146; OpenNeuro publishes all public datasets under CC0)
- Natural record: One complete UNIT1 NIfTI volume of one subject's first session (ses-01), 192x300x320 voxels, emitted in native NIfTI voxel order (x fastest)
- Estimated samples: 20
- Estimated primary values: 368,640,000
- Estimated download bytes: 540,000,000
- Estimated primary bytes: 737,280,000
- Decode path: curl the selected sub-XXXX/ses-01/anat/sub-XXXX_ses-01_UNIT1.nii.gz objects (anonymous public S3, ~26-27.5 MB each, pinned size+ETag from the S3 listing) -> Python gzip -> parse the 352-byte NIfTI-1 header (datatype 16 float32, dims 192/300/320, scl_slope 1, scl_inter 0, vox_offset 352) -> struct.unpack little-endian float32 -> assert every value is an exact integer in 0..4095 -> pack as little-endian uint16. Pure stdlib (gzip, struct). Choose 20 subjects evenly spaced over the 418 sub-* prefixes (ses-01 only)
- Novelty kind: new_quantity
- Measurement type: mri_mp2rage_uni_ratio_image
- Instrument line: Siemens MAGNETOM Prisma fit 3T, MP2RAGE wip900C (VE11C)
- Archive collection: OpenNeuro (s3://openneuro.org) ds004146 QTAB
- Novelty evidence: No recipe, registry, ledger or downstream hit for 'mp2rage', 'UNIT1', 'qtab' or 'ds004146' (novelty.py --terms; registries grepped directly because novelty.py --url crashes with 'Invalid IPv6 URL' on any URL). The mri_volume vocabulary entry holds T1w f32, BOLD i16, a FreeSurfer T1 mgz u8 and aseg labels; there is also a GRE fieldmap phasediff at i16. None of these is an MP2RAGE ratio image, whose uniformly random noise background over the full 0..4095 range is a statistical regime of its own, unlike the near-zero Rician background of ordinary magnitude MRI
- Homogeneity: One site and one scanner (Siemens Prisma_fit, St Lucia, syngo MR E11), one protocol (MP2RAGE_wip900C_VE11C, TR 4 s, 0.8 mm iso), one conversion (dcm2niix v1.0.20190410). Header checked identical for sub-0001/0050/0150/0250/0350/0420: dims (192,300,320), float32, slope 1/intercept 0, pixdim 0.8 mm. One series only: UNI. Not emitted: inv-1/inv-2 magnitude, UNIT1_denoised, T2w, FLAIR. ses-01 only
- Risks: (1) Strict v2: the non-zero voxels are nearly uniform 12-bit noise (probe H0 11.57 bits on non-zero voxels), the near-uniform regime that has collided on d_bf/c_top3 before (swisstopo quantized-mesh case). What should separate it is 37% exact zeros from defacing, the 12-bit ceiling (top nibble always 0) and smooth brain tissue in the volume centre; probe zlib 1.91 on the leading 300k voxels. (2) Width honesty: the source container is float32, but the values are exact integers 0..4095 (Siemens 12-bit DICOM), so uint16 is the native width. (3) Twins are separate subjects; evenly spaced ses-01 selection may include co-twins (different people, acceptable). (4) The 1 GB cap allows at most about 27 volumes; 20 planned
- Probe evidence: S3 listing (anonymous) of ds004146/sub-0001/ shows ses-01 and ses-02 anat UNIT1.nii.gz at 26,458,097 and 26,826,023 bytes; sub-0420 ses-01 27,227,913 bytes (ETag af131321045cfa9f120663d11d01454d). 418 sub-* prefixes counted. A 400 KB range GET of sub-0001 ses-01 UNIT1 was gunzipped: NIfTI datatype 16, dims (192,300,320), vox_offset 352. All 303,425 decoded voxels are exact integers, min 0, max 4095, 3,957 distinct values, 37.5% zeros, uint16 zlib-9 ratio 1.91. 4 KB header range GETs of 5 further subjects gave identical headers. The JSON sidecar shows ImageType UNI, Siemens Prisma_fit, dcm2niix. dataset_description.json says License CC0

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_104316_832200.jsonl`).
