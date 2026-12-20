# AOMIC-PIOP1 (OpenNeuro ds002785, CC0) FreeSurfer 6.0.1 Destrieux Cortical Parcellation + Subcortical Segmentation Volumes (mri/aparc.a2009s+aseg.mgz: FreeSurferColorLUT codes 0-255 for aseg structures and 11101-12175 for 148 Destrieux gyral/sulcal cortical labels, 256^3 1 mm conformed grid), One Subject Volume per Sample, UInt16

- Candidate id: `openneuro_ds002785_aomic_freesurfer_aparc_a2009s_aseg_labels_u16`
- Width: uint16
- Quantity: Per-voxel anatomical label code (FreeSurferColorLUT), whole-brain: subcortical aseg codes (<256) plus lh/rh Destrieux a2009s cortical parcel codes 11101-11175 / 12101-12175
- Source: https://openneuro.org/datasets/ds002785
- Resources: https://s3.amazonaws.com/openneuro.org?prefix=ds002785/derivatives/freesurfer/&delimiter=/&list-type=2, https://s3.amazonaws.com/openneuro.org/ds002785/derivatives/freesurfer/sub-0001/mri/aparc.a2009s%2Baseg.mgz, https://s3.amazonaws.com/openneuro.org/ds002785/dataset_description.json
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds002785/dataset_description.json
- License quote: "Name": "AOMIC-PIOP1", ... "License": "CC0", ... "DatasetDOI": "10.18112/openneuro.ds002785.v2.0.0" (the derivatives/freesurfer tree belongs to the same OpenNeuro dataset)
- Natural record: One subject's complete aparc.a2009s+aseg.mgz label volume (256x256x256 = 16,777,216 voxels)
- Estimated samples: 28
- Estimated primary values: 469,762,048
- Estimated download bytes: 12,000,000
- Estimated primary bytes: 939,524,096
- Decode path: curl the S3 objects (pin key, size, single-part ETag=MD5 from the ListObjectsV2 listing); Python gzip.decompress -> MGH header (big-endian: version=1, width/height/depth=256, nframes=1, type=1 MRI_INT, verified on sub-0001 by range probe) -> struct.unpack('>i') 16.7M int32 voxels starting at byte 284 -> check all values are in 0..12175 -> write little-endian uint16 in native voxel order. Pick 28 evenly spaced subjects from the 216 sub-* directories, sorted.
- Novelty kind: new_content_same_modality
- Measurement type: segmentation_label_map
- Instrument line: freesurfer_v6_aparc_a2009s_destrieux_parcellation_plus_aseg (Philips 3T T1w, AOMIC PIOP1)
- Archive collection: openneuro.org S3 (ds002785 derivatives/freesurfer)
- Novelty evidence: novelty.py --terms aparc a2009s: no recipe/registry/ledger/downstream match. FreeSurfer material in the corpus: aseg labels u8 (ds002790, a different file, dataset and width; codes <256 only), thickness f32, white-surface faces i32, T1.mgz u8. The only 16-bit segmentation_label_map families are bia_sbiad962 arabidopsis cell-instance labels and zenodo_vacv cryo-ET segmentation. The Destrieux codes form a sparse two-cluster code set (aseg <256 plus 11101-12175), unlike instance-ID labels.
- Homogeneity: Single pipeline (FreeSurfer 6.0.1 recon-all, build-stamp freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a), one scanner cohort (AOMIC PIOP1, Philips 3T T1w), identical 256^3 conformed grid and LUT for every sample. Only the one aparc.a2009s+aseg file per subject; no DKT/aparc+aseg siblings.
- Risks: Strict v2: very compressible, about 85% zero background. It could land near other run-heavy label rasters on d_bf. Mitigants: the code set is distinctive (about 190 sparse codes, high byte used by cortex voxels), and seg maps have usually scored STRONG. Range probe of sub-0001 (first ~29% of the volume): 46 distinct codes, 1.3% of voxels >255, max 12174. The full volume will be higher because the probe was mostly the top background slab. Same OpenNeuro dataset as the accepted ds002785 white-faces i32, but a different file and quantity. The builder should confirm no subject lacks the file.
- Probe evidence: S3 ListObjectsV2: sub-0001/mri/aparc.a2009s+aseg.mgz is 407,099 bytes, ETag 6a11d3e97c8925ff8e3000e416eba2d8, 2020-07-20. 216 sub-* prefixes under derivatives/freesurfer/. One-byte range GET on sub-0216's file returned 206. A 64 KB range-GET gunzip gave the header 1,256,256,256,1,type 1 and value stats above. dataset_description.json shows License CC0.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_091422_751263.jsonl`).
