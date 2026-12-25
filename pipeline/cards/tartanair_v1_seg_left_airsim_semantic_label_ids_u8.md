# TartanAir V1 (CMU AirLab, Unreal Engine/AirSim photo-realistic simulation; HF theairlabcmu/tartanair, CC BY 4.0 project terms / BSD-3-Clause HF card): Native UInt8 Per-Pixel Simulator Semantic-Segmentation IDs of the Left Camera (seg_left/*.npy, '|u1', 480x640). Piecewise-constant label maps with environment-specific object IDs scattered over 0-255, about 10-30 IDs per frame. Row-major as stored, 128-byte .npy header dropped. One complete frame per sample: 12 frames at an even stride in member-name order from each of the 36 seg_left.zip archives (18 environments x Easy/Hard), about 432 frames. UInt8

- Candidate id: `tartanair_v1_seg_left_airsim_semantic_label_ids_u8`
- Width: uint8
- Quantity: Per-pixel semantic object/class ID rendered by the AirSim segmentation camera (uint8 label id; each environment has its own mesh-to-ID mapping), 640x480 per frame
- Source: https://huggingface.co/datasets/theairlabcmu/tartanair
- Resources: https://huggingface.co/datasets/theairlabcmu/tartanair/resolve/main/abandonedfactory/Easy/seg_left.zip, https://huggingface.co/api/datasets/theairlabcmu/tartanair/revision/65e00180ea952475878a748543e11e9ec20beaac, https://theairlab.org/tartanair-dataset/
- License: CC-BY-4.0 (project terms of use); HF dataset card: BSD-3-Clause
- License evidence: https://theairlab.org/tartanair-dataset/
- License quote: Term of use: 'This work is licensed under a Creative Commons Attribution 4.0 International License.' The HF card theairlabcmu/tartanair declares license: bsd-3-clause. This is the same evidence as the accepted tartanair_optical_flow_f32 manifest.
- Natural record: One rendered segmentation frame (one .npy member: 480x640 uint8 IDs, 307,200 values)
- Estimated samples: 432
- Estimated primary values: 132,710,400
- Estimated download bytes: 50,000,000
- Estimated primary bytes: 132,710,400
- Decode path: curl reads the 22-byte EOCD of each of the 36 seg_left.zip files (no zip64; e.g. abandonedfactory/Easy has 15,540 entries, CD 1.94 MB at offset 154,501,302) and range-fetches each central directory (0.8-1.9 MB). It then picks 12 *_left_seg.npy members per zip at an even stride and range-fetches each local header plus its deflate body (500 B-25 KB). Python uses zlib.decompress(wbits=-15), checks the .npy header (descr '|u1', shape (480, 640), fortran_order False) and keeps the 307,200 bytes after the 128-byte header. HF resolve redirects to the xet CDN and range requests work; pin revision 65e00180 and the x-linked-etag per zip.
- Novelty kind: new_source
- Measurement type: segmentation_label_map
- Instrument line: tartanair_airsim_segmentation_camera
- Archive collection: huggingface.co/theairlabcmu
- Novelty evidence: TartanAir already supplies tartanair_optical_flow_f32 (dense_vector_field, 32-bit), but no recipe or downstream family uses its seg_left/seg_right zips: novelty.py --terms tartanair finds only the flow families. segmentation_label_map has 17 members, all annotation masks (COCO panoptic, MSD, SAROS, CellMap, aseg, BBBC038, CaFFe, GOOSE LiDAR). None are simulator-rendered ID maps. A probe-level Strict v2 feature check on 6 decoded frames (NumericFeaturesV2 median vector, z-scored against the 867-family 8-bit library via strict_v2.load_library) put the nearest family at fdist 0.275 (coco_panoptic_category_id_u8), then CaFFe 0.386 and NIC ice chart 0.594. All are well above the 0.15 clone threshold.
- Homogeneity: One series: the left-camera segmentation IDs only. seg_right is a stereo sibling and is not emitted, and depth, flow and image are not touched. All frames come from the same AirSim segmentation renderer at 640x480 uint8. Environments differ only in which IDs occur, under the same generation process. Frames are sampled evenly across all 36 environment/difficulty archives.
- Risks: The IDs are categorical (render-engine object IDs, no magnitude ordering), though the corpus accepts label maps as numeric material. Strict v2 compression criteria were not run, only the feature distance. Frames are very compressible (deflate 12-600x), so a few near-constant frames (sky or water views in ocean/seasidetown) may raise a fill warning. The builder could skip frames where a single ID covers 95% or more. Same archive as an accepted f32 recipe, but a different file family and quantity.
- Probe evidence: HEAD/resolve: seg_left.zip x-linked-size 156,442,993 (abandonedfactory/Easy). A 64 KB tail range listed members like abandonedfactory/Easy/P011/seg_left/002376_left_seg.npy (deflate, 307,328 bytes uncompressed). The EOCD for 3 zips reads 15,540, 7,039 and 7,807 entries. Two members were range-fetched and inflated: npy header {'descr': '|u1', 'shape': (480, 640)}; frame 000245 had 26 distinct IDs (205, 199, 252, 246, ...), frame 000689 had 11. HF API: 36 seg_left.zip across 18 environments; revision sha 65e00180ea952475878a748543e11e9ec20beaac.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_8bit/scout.20261225_081753_802590.jsonl`).
