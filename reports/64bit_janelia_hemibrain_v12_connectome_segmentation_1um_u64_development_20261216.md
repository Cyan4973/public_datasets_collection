# Janelia FlyEM hemibrain v1.2 body-ID segmentation (1024 nm, uint64): development report

## Outcome

Accepted `janelia_hemibrain_v12_connectome_segmentation_1um_u64`. The recipe collects the whole proofread body-ID segmentation of the FlyEM hemibrain v1.2, the FIB-SEM connectome of the adult *Drosophila* central brain, at the published 1024 nm pyramid level. Each sample is one complete z-section stored as native little-endian uint64.

This is the corpus's first 64-bit segmentation label map. Accepted label maps so far are at 8, 16 and 32 bits; the 32-bit one is the COCO panoptic segment-ID map, also kept downstream as `coco_panoptic_segment_id_u32`. The novelty is therefore new content in a known modality, from a new source (Janelia FlyEM) and at a new width. It is not a new modality, as the scout card claimed.

## Source and rights

- Bucket: `gs://neuroglancer-janelia-flyem-hemibrain`, read anonymously over HTTPS.
- `v1.2/segmentation/info`: 3,472 bytes, MD5 `e37f656ecca8276fdd56788ad4fc2880`.
- `v1.2/segmentation/1024.0x1024.0x1024.0/0.shard`: 21,758,008 bytes, MD5 `f48497b172c7bef9eca54a85ec46d414`. Last modified 2020-12-12; hemibrain v1.2 was released 2020-12-23.
- License: CC BY 4.0. The Janelia hemibrain page states "Hemibrain is licensed under CC-BY" and links to CC BY 4.0. The bucket README names the bucket as the distribution of "The hemibrain EM data and proofread reconstruction".
- The official v1.2 Neuroglancer view linked from that page (`flyem-views/hemibrain/v1.2/base.json`) loads its segmentation layer from `precomputed://gs://neuroglancer-janelia-flyem-hemibrain/v1.2/segmentation`, the exact layer pinned here.
- Cite Scheffer et al., *eLife* 2020;9:e57443.

## Shape and conversion

- **Container.** `neuroglancer_uint64_sharded_v1` with shard_bits=0, minishard_bits=0, preshift_bits=9, identity hash, and gzip on both data and minishard index. The minishard index lists 140 of the 150 chunks in the 5x5x6 grid of 64³ chunks; chunk ids are compressed Morton codes.
- **Chunks.** Each chunk is gzip'd uint64 compressed_segmentation with 8³ blocks. Block encoded_bits histogram: {0: 30,064, 1: 181, 2: 194, 4: 655, 8: 18,429, 16: 4,141}. Edge chunks are truncated to the 269/309/324 bounds.
- **Absent chunks.** The 10 chunks not in the index sit at grid x=4, z=4..5. They are filled with background 0 (Neuroglancer convention) and counted in `ingest_stats.json`.
- **Output.** Values are the source body IDs, unchanged. Each kept z-plane is 309 rows x 269 columns, x fastest, written as raw LE uint64.
- **Tissue-extent rule.** A section is kept only if at least 20% of its voxels are nonzero. This keeps the contiguous run z=40..280 and drops 83 boundary sections (z=0..39 and z=281..323; z=0..10 are entirely empty). verify.sh re-applies the rule.
- The 1024 nm level is the finest published level that fits the 1 GB cap; the 512 nm level would decode to 1.72 GB. FlyEM does not document its downsampling method.

## Accepted output

- Primary samples: 241 (z=40..280), each 83,121 values (664,968 bytes).
- Primary values: 20,032,161.
- Primary bytes: 160,257,288.
- Value range: 0..7,112,626,758, using 27-33 bits; bytes 5-7 are always zero.
- Distinct nonzero body IDs: 1,363,865. Labelled voxels: 9,657,383.
- IDs above 2^32: 1,637,097 labelled voxels (17.0%). Every kept plane contains at least one.
- Zero fraction per plane: 0.376-0.798, mean 0.518. Distinct values per plane: 5,747-19,397.
- Aggregate SHA-256: `ce7b637873b7416aff47520742797e7b5faf8cf0306e61052c4047b9c623f5d9`.
- Strict v2: STRONG.
  - best_bf 7.39, top operation `zl.sparse_num`, gap_pct -1.09.
  - Nearest family: `sec_fsd_shares_preferred_stock_shares_outstanding_i64`, fdist 1.56.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Reproducibility.** I ran `verify.sh` myself and it passed (`verify ok samples=241 bytes=160257288`). Its per-voxel reference decoder imports nothing from the build module and compares every plane byte for byte. build.sh runs a synthetic self-test and then reads only local files. No network calls or credentials appear in build.sh, verify.sh or the scripts.
- **Decode correctness**, tested from the bytes with stdlib `array('Q')` and `struct`:
  - Label equality between voxel pairs peaks at offset 1 (0.177) and offset 269 (0.176, the row stride). It is about 0.12 at offsets 268 and 270, and about 0.0004 at offset 309.
  - It is flat across x%8 and y%8 (0.170-0.183).
  - It shows no discontinuity at the x/y/z chunk boundaries 64, 128, 192 and 256.
  - Together these confirm the Morton chunk placement, in-block index order and stride.
- **Absent chunks.** Columns x=250..268 are already all zero at z=240..255, where the x=4 chunks are present, so the absent chunks hide no tissue.
- **Material.**
  - Values are typical hemibrain body IDs (for example 5812990369 and 5813040277).
  - The field is fragmented at 1 µm. 21,281 bodies with at least 100 voxels cover 71.1% of labelled voxels; 1,192,547 singleton IDs cover 12.3%.
  - Adjacent planes share labels at only about 0.2 of co-labelled voxels, and every plane's SHA-256 is unique.
  - The IDs are categorical labels. They follow the accepted segmentation-label-map precedent, including the COCO panoptic u32 segment-ID series.
- **Rights.** I opened the Janelia page, the bucket README and the official v1.2 view JSON myself.
- **Novelty.**
  - `novelty.py` found no accepted, registry or downstream entry from this source.
  - The only overlap is the unaccepted staging candidate `bossdb_microns_minnie65_static_segmentation_2um_u64`. If it comes to judgment, compare it against this family.
  - I corrected `novelty_kind` from the scout's `new_modality` to `new_content_same_modality`.
