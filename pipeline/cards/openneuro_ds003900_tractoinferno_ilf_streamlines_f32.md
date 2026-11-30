# TractoInferno (OpenNeuro ds003900) RBX-flow Left Inferior Longitudinal Fasciculus Tractography Streamline Point Coordinates, Native Float32 TrackVis .trk

- Candidate id: `openneuro_ds003900_tractoinferno_ilf_streamlines_f32`
- Width: float32
- Quantity: 3-D coordinates (voxmm space, mm) of white-matter fibre streamlines from diffusion-MRI tractography. TractoFlow made the tracks and RBX-flow extracted the bundles. Each streamline is a polyline of float32 (x,y,z) points with sub-millimetre to millimetre steps.
- Source: https://openneuro.org/datasets/ds003900
- Resources: https://s3.amazonaws.com/openneuro.org/ds003900/derivatives/trainset/sub-1001/tractography/sub-1001__ILF_L.trk, https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds003900/derivatives/trainset/&delimiter=/, https://s3.amazonaws.com/openneuro.org/ds003900/dataset_description.json
- License: CC0-1.0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds003900/dataset_description.json
- License quote: "License": "CC0" (dataset_description.json of ds003900, 'TractoInferno: A large-scale, open-source, multi-site database for machine learning dMRI tractography')
- Natural record: One subject's ILF_L bundle file (sub-XXXX__ILF_L.trk). Each holds thousands to tens of thousands of streamlines, ~5-40 MB, or ~1-10 M float32 values. Emit the interleaved xyz point stream as the primary sample. Per-streamline point counts (int32) are auxiliary.
- Estimated samples: 45
- Estimated primary values: 145,000,000
- Estimated download bytes: 590,000,000
- Estimated primary bytes: 580,000,000
- Decode path: curl each .trk from the public OpenNeuro S3 bucket. Find subjects with a prefix listing; trainset has 198 subjects and not every subject has every bundle. TrackVis TRK v2 is a 1000-byte little-endian header. Check: id_string 'TRACK', hdr_size==1000 at offset 996, n_scalars==0 at offset 36, n_properties==0 at offset 238, n_count at offset 988. Then, for each streamline, read an int32 point count n followed by n*3 float32 xyz. Pure struct/array stdlib. Verify the streamline count equals n_count and that bytes are consumed exactly. Emit xyz float32 LE in file order, with n per streamline as an auxiliary series.
- Novelty kind: new_modality
- Measurement type: tractography_streamlines
- Instrument line: Diffusion-MRI tractography (TractoFlow 2.1.1 tracking + RBX-flow 1.1.0 bundle recognition), multi-site clinical/research dMRI
- Archive collection: openneuro.org/ds003900
- Novelty evidence: No tractography or streamline type in novelty.py --vocabulary. The nearest geometry types are neuron_morphology (Janelia MouseLight SWC trees), mesh_geometry, mocap_marker_positions and laser_range xyz, none of which is dMRI fibre tracking. --type tractography_streamlines and --archive openneuro.org/ds003900 return 0. URL and terms (tractoinferno, trk, streamline) match nothing in the registry, ledger or downstream. Local OpenNeuro families (ds000030, ds003097, ds004212, ds004584, ds007738) are different datasets. ds003097 DTI tensors are voxel fields, not tractograms.
- Homogeneity: One bundle type (ILF_L), one pipeline (TractoFlow 2.1.1 + RBX-flow 1.1.0), one coordinate convention (TRK voxmm at 1 mm isotropic, voxel_size (1,1,1) in the probed header), and no per-point scalars. Subjects come from the multi-site cohort but are processed identically. Do not mix bundles (CC_Fr_2 files are 30-97 MB with different geometry) or splits beyond what is needed. Use trainset subjects in listing order, skipping subjects without ILF_L.
- Risks: (1) Byte-level breadth: smooth interleaved xyz polylines might sit near goose_vls128_sweep_xyz_f32 (interleaved xyz) or mouselight per-axis f32 coordinates. The difference is very small point-to-point deltas, the int32 count framing removed, and bundle-coherent curvature, but this is the main risk. (2) ILF_L is present in ~8/10 sampled subjects, so ~55 subjects must be listed to get ~45 files. (3) Size varies 5-40 MB per file, which is fine. Cap the total around 600 MB. (4) The OpenNeuro S3 bucket is public and anonymous. Builders should pin the snapshot via the dataset_description/CHANGES ETag.
- Probe evidence: An S3 listing of derivatives/ found 198 trainset, 58 validset and 28 testset subjects. Per subject there are up to 24 bundle .trk files (sub-1001: 18 files, 301 MB). ILF_L sizes in 10 sampled trainset subjects: 16.3, 6.8, 7.1, 11.9, 11.7, missing, 39.2, 5.5, 14.4, 16.7 MB. A range GET of bytes 0-8191 of testset sub-1006__AF_L.trk decoded as 'TRACK', dim (142,174,120), voxel (1,1,1), n_scalars 0, n_properties 0, n_count 18375, hdr_size 1000. The first streamline has 35 points, e.g. (128.93,72.45,26.56),(126.74,70.43,26.41),... A 1-byte range GET of trainset sub-1001__ILF_L.trk returned 206. dataset_description.json reads License CC0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_010938_513184.jsonl`).
