# MPI-Leipzig Mind-Brain-Body (OpenNeuro ds000221, CC0): Siemens Verio 3T Dual-Echo GRE B0 Field-Map Phase-Difference Volumes (acq-GEfmap phasediff, TE 5.19/7.65 ms, 88x88x64), Native Stored 12-bit Wrapped-Phase Codes 0..4094 as Int16 (scl_slope 2, scl_inter -4096), One Field-Map Run per Sample

- Candidate id: `openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16`
- Width: int16
- Quantity: Wrapped B0 phase difference between two gradient echoes, per voxel. Stored code 0..4094 maps linearly to -pi..+pi via the NIfTI slope 2 and intercept -4096. Inside the head it is a smooth field with 2-pi wrap discontinuities; outside it is near-uniform random phase noise.
- Source: https://openneuro.org/datasets/ds000221
- Resources: https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds000221/sub-, https://s3.amazonaws.com/openneuro.org/ds000221/sub-010002/ses-01/fmap/sub-010002_ses-01_acq-GEfmap_run-01_phasediff.nii.gz, https://s3.amazonaws.com/openneuro.org/ds000221/dataset_description.json
- License: CC0-1.0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds000221/dataset_description.json
- License quote: "Name": "MPI-Leipzig_Mind-Brain-Body", "BIDSVersion": "1.0.1", "License": "CC0"
- Natural record: One BIDS phasediff NIfTI (one GE field-map run of one subject-session), 88x88x64 = 495,616 voxels
- Estimated samples: 620
- Estimated primary values: 307,281,920
- Estimated download bytes: 489,577,001
- Estimated primary bytes: 614,563,840
- Decode path: curl each sub-*/ses-*/fmap/*_acq-GEfmap_run-*_phasediff.nii.gz. The 620 keys and sizes come from a paginated S3 ListObjectsV2 of prefix ds000221/ filtered on 'phasediff.nii.gz'; pin them. Python gzip, then parse the NIfTI-1 header (struct): check sizeof_hdr 348, datatype 4 (int16), dim 3 x 88x88x64, vox_offset 352, scl_slope 2, scl_inter -4096. Emit the raw stored int16 codes little-endian, unchanged. Verify range 0..4094, check the value-count and sha256 of the voxel bytes, and dedup identical volumes by hash. Sidecar JSONs (EchoTime1/2, Manufacturer Siemens, Verio) can be pinned as metadata.
- Novelty kind: new_modality
- Measurement type: mri_phase_difference_fieldmap
- Instrument line: siemens_verio_3t_dual_echo_gre_fieldmap
- Archive collection: openneuro
- Novelty evidence: novelty.py --url s3 ds000221 --terms phasediff fieldmap ds000221: no URL matches and no term matches in recipes, registry, ledger, downstream or downstream_registry. --type mri_phase_difference_fieldmap: 0 members. No phasediff/fieldmap/QSM attempt is in the registry or ledger. Existing OpenNeuro 16-bit recipes are BOLD magnitude (ds000030), FreeSurfer labels (ds002785), EyeLink pupil (ds000113) and MEG (ds003483); none uses ds000221 or MR phase. Prescreen: I ran strict_v2.extract_v2_vector on 3 full volumes plus 1 partial and standardized against the 813-entry 16-bit library. Nearest fdist was 0.21-0.26 (tr_ood:ign_lidarhd_intensity_u16), then movebank eobs acc 0.25-0.29 and the AWQ f16 scales 0.31. All are well above the 0.15 clone threshold.
- Homogeneity: One scanner (Siemens Verio 3T), one protocol (acq-GEfmap dual-echo GRE, TE1 5.19 ms / TE2 7.65 ms), one grid (88x88x64), one stored lattice (int16 codes 0..4094, slope 2, intercept -4096) for all 620 runs. All 620 phasediff keys carry acq-GEfmap. Magnitude images and spin-echo EPI field maps are excluded, so the series is a single homogeneous scalar.
- Risks: (1) About 60% of voxels are near-uniform 12-bit background phase noise. The probes show this regime does not collide (fdist >= 0.21), but d_bf and c_top3 were not measured. (2) 12 bits used in int16 (high byte 0..15). That is honest native storage, not hollow, but not full 16-bit. (3) 7 size collisions in the listing are different subjects (birthday coincidences); dedup by voxel hash anyway. (4) The OpenNeuro S3 tree has been stable since 2024-10 (LastModified); pin sizes and ETags.
- Probe evidence: S3 ListObjectsV2 (paginated) of ds000221/: 620 phasediff.nii.gz over 317 subjects, 489,577,001 bytes total, all acq-GEfmap. One-byte-scale range GETs returned 200. Partial gunzip of sub-010001 ses-02 run-01 gave dim (3,88,88,64), datatype 4, bitpix 16, vox_offset 352, slope 2.0, inter -4096, descrip 'TE=7.7;phase=1', min 0, max 4094, 4095 distinct codes. Three full volumes (sub-010042, sub-010175, sub-010301) each decompress to exactly 991,232 voxel bytes. The sidecar JSON shows Siemens Verio, EchoTime1 0.00519, EchoTime2 0.00765. dataset_description.json says License CC0.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_234248_262069.jsonl`).
