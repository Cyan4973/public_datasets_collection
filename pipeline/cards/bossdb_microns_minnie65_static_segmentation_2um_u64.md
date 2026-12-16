# IARPA MICrONS Cortical mm^3 (minnie65, mouse visual cortex serial-section TEM, CC BY 4.0) Static Flat Neuron Segmentation (BossDB open-data mirror): Per-Voxel PyChunkedGraph Root IDs at the 2048x2048x2560 nm Pyramid Level (752x512x204), One z-Section per Sample, Native UInt64

- Candidate id: `bossdb_microns_minnie65_static_segmentation_2um_u64`
- Width: uint64
- Quantity: Per-voxel agglomerated segment root ID (uint64 ChunkedGraph-encoded IDs near 8.6e17, about 60 bits, with layer/chunk/counter bit fields) of the MICrONS minnie65 static segmentation at the coarsest stored scale that fits the cap. 0 is background.
- Source: https://www.microns-explorer.org/cortical-mm3
- Resources: https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/seg/info, https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/seg/2048x2048x2560/0.shard, https://www.microns-explorer.org/terms-and-conditions
- License: CC BY 4.0
- License evidence: https://www.microns-explorer.org/terms-and-conditions
- License quote: available under the Creative Commons Attribution 4.0 International Public Licence (MICrONS Explorer Terms and Conditions, which reproduce the CC BY 4.0 grant with no non-commercial clause)
- Natural record: One z-section (752 x 512 = 385,024 voxels) of the complete MICrONS minnie65 static segmentation volume at the 2048x2048x2560 nm pyramid level. The whole volume (78.5M voxels, 628 MB) is the natural object and fits under the 1 GB cap.
- Estimated samples: 204
- Estimated primary values: 78,544,896
- Estimated download bytes: 142,380,000
- Estimated primary bytes: 628,359,168
- Decode path: Same pure-stdlib path as the hemibrain candidate. Neuroglancer uint64 sharded v1 with shard_bits=0 and minishard_bits=0 (single 0.shard), gzip minishard index of 3n uint64 deltas, gzip chunk data in compressed_segmentation (8x8x8 blocks, 64^3 chunks). The compressed Morton chunk id runs over grid dims (12,8,4); edge chunks are truncated to [752,512,204] and absent chunks are 0. Emit each z-plane x-fastest as little-endian uint64. I validated it on 2 real chunks during scouting: 82-92k distinct IDs per 64^3 chunk, 99.6% nonzero, max 864,691,137,197,077,313.
- Novelty kind: new_source
- Measurement type: segmentation_label_map
- Instrument line: microns_minnie65_sstem_chunkedgraph_segmentation
- Archive collection: bossdb-open-data.s3.amazonaws.com/iarpa_microns
- Novelty evidence: novelty.py --url (BossDB minnie65 seg) and --terms (microns, minnie65, connectomics) return no match anywhere. No bossdb archive in the corpus, and no 64-bit segmentation family. Local zlsim prescreen: nearest library family is uci_superconductivity_material_features_f64 at percentile distance 0.140; foreign winners reach only 2.9-3.9x. Distance to the companion hemibrain candidate is 0.283 (and 0.220 to a probed H01 chunk), so it is a different regime. The IDs fill about 60 of 64 bits with ChunkedGraph bit-field structure, unlike hemibrain's 33-bit body IDs.
- Homogeneity: One static segmentation snapshot, one scale level, one quantity (root ID). All samples are z-planes of the same grid. Do not mix with the newer seg_m1300 or other MICrONS layers (nuclei, clefts, autoseg) or other scales.
- Risks: (1) The exact materialization version of the BossDB 'seg' layer is not stated in its info file (probably the original v117 static release). The builder should pin the shard size and an MD5/SHA and describe it as the BossDB-hosted static flat segmentation. The newer seg_m1300 on GCS has a 2048 nm level of 855x631x436 (1.88 GB) that exceeds the cap. (2) At 2 µm voxels, about 35% of voxels in a chunk carry distinct IDs, so the field is high-cardinality, fragment-like rather than long runs. It is real material, but the judge may question its meaning; it is the published downsampled pyramid level. (3) Boundary z-planes may be mostly background; report the per-slice zero share and apply the same tissue-extent rule as the hemibrain candidate. (4) The BossDB bucket hosts mixed licenses overall, so cite the MICrONS-specific CC BY 4.0 terms page. (5) The 142 MB shard is downloaded whole, which is reasonable for 628 MB of kept output.
- Probe evidence: GET seg/info: uint64 compressed_segmentation sharded. Scale 2048x2048x2560 has size [752,512,204], shard_bits 0, minishard_bits 0. HEAD seg/2048x2048x2560/0.shard: Content-Length 142,371,785. The minishard index lists 384 chunks (median 175 KB, max 926 KB). I range-decoded 2 chunks, [9,1,2] and [7,1,2]: 92,094 and 82,307 unique IDs, 99.6% nonzero, max 864691137197077313. The microns-explorer cortical-mm3 page links /terms-and-conditions, which states the CC BY 4.0 licence.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_020927_723221.jsonl`).
