# H01 Human Temporal Cortex Petavoxel Connectome (Shapson-Coe et al. 2024, CC BY 4.0): c3 Agglomerated Neuropil Segmentation at the Published 4096x4096x4224 nm Pyramid Level (1008x697x42), One z-Section per Sample, Native UInt64 Segment IDs

- Candidate id: `google_h01_c3_neuropil_segmentation_4um_u64`
- Width: uint64
- Quantity: Per-voxel uint64 segment IDs from the H01 c3 neuropil segmentation (flood-filling-network agglomeration) at one published downsampled pyramid level. Sampled IDs reach about 1e10 to 3e10 (beyond 2^32); 0 is background.
- Source: https://h01-release.storage.googleapis.com/landing.html
- Resources: https://storage.googleapis.com/h01-release/data/20210601/c3/info, https://storage.googleapis.com/h01-release/data/20210601/c3/4096.0x4096.0x4224.0/0.shard, https://storage.googleapis.com/h01-release/data/20210601/c3/2048.0x2048.0x2112.0/0.shard, https://h01-release.storage.googleapis.com/data.html
- License: CC BY 4.0
- License evidence: https://h01-release.storage.googleapis.com/data.html
- License quote: All released datasets are licensed under a Creative Commons Attribution 4.0 License.
- Natural record: One z-section (1008x697 = 702,576 uint64 values) of the c3 segmentation at the published 4096 nm level. That level has 42 sections covering the whole slab, the same per-z-section convention as the accepted hemibrain and MICrONS recipes.
- Estimated samples: 42
- Estimated primary values: 29,508,192
- Estimated download bytes: 33,149,877
- Estimated primary bytes: 236,065,536
- Decode path: Download one shard with curl: 4096.0x4096.0x4224.0/0.shard, 33,149,877 bytes, md5 I/tHRb0mfoAvORBHUeCjSw==. Format: neuroglancer_uint64_sharded_v1 (shard_bits 0, minishard_bits 0, preshift_bits 8, gzip index and data) holding compressed_segmentation 64^3 chunks. Decode with pure stdlib: 16-byte shard index, gzip minishard index (delta-coded ids, offsets and sizes), then gzip plus compressed_segmentation (8^3 blocks with a LUT offset and bit width, uint64 LUT). Reuse the reader already shipped in the accepted janelia_hemibrain_v12 and bossdb_microns recipes. Probed: the minishard index sits at 33,149,400-33,149,861 with 176 chunks, and a 569,110-byte chunk gunzips to 1,136,260 bytes. Optional alternative: the 2048 nm level (223 MB shard, 2016x1393x83), bounded under 1 GB.
- Novelty kind: new_content_same_modality
- Measurement type: segmentation_label_map
- Instrument line: h01_human_cortex_multibeam_sem_ffn_c3_segmentation
- Archive collection: storage.googleapis.com/h01-release
- Novelty evidence: novelty.py --url h01-release --terms H01 'human cortex' found no matches. Same measurement type at 64 bits: hemibrain (fly, FlyEM body IDs) and MICrONS (mouse, ChunkedGraph root IDs), both rated STRONG. MICrONS showed d_bf 0.36 against hemibrain and a nearest family at fdist 0.91. H01 differs in organism (human), lineage (Google FFN c3) and ID magnitude (about 1e10 to 3e10). It shares no archive_collection or instrument_line.
- Homogeneity: One volume, one segmentation version (20210601 c3), one level, one dtype, full z-sections of the same grid. No mixing of levels or of c2/c3.
- Risks: (1) Third u64 connectome label map: Strict v2 might rate it a clone of hemibrain or MICrONS. This is untested. (2) Outside the round's focus domains. (3) The background share may trigger a fill warning; keep sections with at least 20% labelled voxels, as hemibrain did. (4) Human surgical tissue: the release is de-identified and segment IDs carry no personal data, which should be stated. (5) Only 42 samples at 4096 nm; the 2048 nm level gives 83 if bounded.
- Probe evidence: 2026-12-16: info JSON shows uint64 segmentation with 12 scales. 4096 nm is [1008,697,42] with shard_bits 0. HEAD: the 4096 shard is 33,149,877 bytes, the 2048 shard 223,048,693, the 1024 shard 1,318,150,357. A range GET returned 206. Range reads of the index and one chunk decoded to IDs around 3.3e10. The license sentence is on data.html in the bucket root.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_134143_705110.jsonl`).
