# CZ CryoET Data Portal Dataset 10498 (PACE-tomo, E. coli 70S Ribosomes, EMPIAR-10985 tilt series): AreTomo3 WBP Reconstructed Cryo-Electron Tomograms (436x616x212 voxels at 10.005 Å), Native Float32 MRC

- Candidate id: `czii_cryoet_10498_pacetomo_tomogram_f32`
- Width: float32
- Quantity: Reconstructed cryo-electron tomogram density: weighted-back-projection 3-D reconstructions, not CTF-corrected, made by the portal team with AreTomo3 v2.3.0. Source tilt series: Krios G4, 300 kV, Gatan K3 with BioQuantum energy filter, dose-symmetric ±60°.
- Source: https://cryoetdataportal.czscience.com/datasets/10498
- Resources: https://files.cryoetdataportal.cziscience.com/10498/9x9_ts_01_sort/Reconstructions/VoxelSpacing10.005/Tomograms/100/9x9_ts_01_sort.mrc, https://cryoet-data-portal-public.s3.amazonaws.com/10498/, https://graphql.cryoetdataportal.czscience.com/graphql
- License: CC0-1.0
- License evidence: https://cryoetdataportal.czscience.com/data-submission-policy
- License quote: If I choose to publish this data publicly on the CryoET Data Portal, I understand that (1) anyone will be able to access it subject to a CC0 license, meaning they can download, share, and use the data without restriction
- Natural record: One tomogram MRC file per tilt-series run: 436x616x212 voxels = 56,938,112 float32 values (227,753,472 bytes including a 1024-byte header, no extended header). All 81 raw-processing tomograms in the dataset share exactly this shape and reconstruction settings. Take the first 4 runs by name (9x9_ts_01..04_sort) to stay under the 1 GB cap.
- Estimated samples: 4
- Estimated primary values: 227,752,448
- Estimated download bytes: 911,013,888
- Estimated primary bytes: 910,809,792
- Decode path: curl the MRC files from files.cryoetdataportal.cziscience.com (CloudFront over the public S3 bucket cryoet-data-portal-public). Parse the 1024-byte MRC2014 header with struct: nx, ny, nz, mode=2, and nsymbt=0 confirmed. Then copy the little-endian float32 voxel block verbatim, in z-y-x order. Verify that the size equals 1024+4·nx·ny·nz and that mode==2. Pin sizes from the GraphQL fileSizeMrc field (227753472).
- Novelty kind: new_modality
- Measurement type: cryoet_tomogram
- Instrument line: Thermo Krios G4 300 kV + Gatan K3/BioQuantum (PACE-tomo), AreTomo3 WBP reconstruction
- Archive collection: cryoetdataportal.czscience.com/10498
- Novelty evidence: novelty.py --terms tomogram / cryoet / pace-tomo / cryoetdataportal found no matches. The --url check on the cryoet-data-portal-public bucket found none. --type cryoet_tomogram and --archive cryoetdataportal.czscience.com both returned 0. Nearest existing families are different representations: zenodo_tem_tilt_series_i16 (2-D tilt projections), empiar_10511_k2_counting_movie_frames_u8 (counting frames), the proposed empiar_10017 integrated 2-D micrograph f32, and ct_reconstructed_slice X-ray CT (i16/f32 micro-CT). No reconstructed 3-D cryo-ET volume exists in the corpus. EMDB maps were blocked on license, but this portal states CC0.
- Homogeneity: One dataset, one sample (purified 70S ribosomes in vitreous ice), one microscope and detector, one acquisition scheme, one reconstruction pipeline (AreTomo3 WBP, raw processing, ctfCorrected=false), one voxel size and identical shape for all 81 runs. Denoised and filtered tomogram variants (ids 101/103) are excluded.
- Risks: (1) Only 4 natural samples fit under the 1 GB cap, below the soft ~5-sample guidance; each sample is large (57M values). Fallback if the judge wants more samples: the portal's published OME-Zarr scale-1 level (218x308x106, about 28 MB each). It is blosc-lz4 with byteshuffle, so the builder would need a pure-Python LZ4 block decoder plus unshuffle; that is feasible but slow, and the level is a derived downsample. (2) Values are tiny, about ±1.2e-4, and noise-dominated, so the byte gate could find the series near other noisy float32 imaging (e.g. the pending EMPIAR-10017 micrograph). (3) Other portal datasets were deliberately rejected: the Caltech ETDB sets (10201-10226) are integer-valued floats, and 10014/10023/10218 are mode-0 int8.
- Probe evidence: The GraphQL query returned 81 raw tomograms for dataset 10498, all 436x616x212 with fileSizeMrc 227753472, WBP, AreTomo3 v2.3.0, ctfCorrected false. Dataset metadata reads 'raw tilt series were originally deposited in EMPIAR-10985'. A range GET of the MRC header gave mode=2 and nsymbt=0. Two aligned 64-256 KB mid-file range reads of 9x9_ts_01_sort.mrc gave 0% integer-valued, 16,381 of 16,384 values unique, range -1.2e-4..1.15e-4, and all four byte lanes in use (256/256/256/17 distinct). By contrast, probes of datasets 10215/10216/10219/10241/10207/10203/10201/10208 found integer-valued floats, and 10014/10023/10218 were mode 0. The data-submission policy page states CC0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_021312_741736.jsonl`).
