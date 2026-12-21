# DSEC LiDAR ground-truth event-frame disparity uint16 development

## Outcome

Accepted `dsec_lidar_gt_event_disparity_u16`. The recipe collects ground-truth stereo disparity maps from DSEC, the stereo event-camera driving dataset of the UZH Robotics and Perception Group (Gehrig, Aarents, Gehrig, Scaramuzza, RA-L 2021). The disparity comes from accumulated Velodyne VLP-16 LiDAR scans projected into the rectified left Prophesee event-camera frame.

This is a new source for a modality that already exists elsewhere. The only local `stereo_disparity_map` family is `middlebury_stereo_2005_2006_fullsize_gt_disparity_u8`: 8-bit, dense, integer-pixel structured light. The nearest 16-bit concepts are the dense metric depth frames `tum_rgbd_depth_u16` and `cvut_tless_kinect2_tof_depth_frames_u16`. This recipe instead holds sparse, LiDAR-projected inverse depth on a 1/256 px lattice, from outdoor driving scenes. Strict v2 measured it STRONG: nearest family `supertux_level_solid_tilemap_tile_ids_u16` at fdist 0.58, with no redundant or sibling series.

## Source and rights

- Source: official DSEC download host `https://download.ifi.uzh.ch/rpg/DSEC/train/<seq>/<seq>_disparity_event.zip`, all 41 training sequences (Interlaken, Thun, Zurich).
- Zips: 41 files holding 26,384 PNG members and 3,273,019,219 bytes in total, Last-Modified 2021-10-17.
- Selection: `members.tsv` (SHA-256 `91075516c7f4265ba5b6a14cf3ee6188cb8d0bef5763e5d258f37a210d7e06e1`) pins 656 members. For each it records the zip size, local-header offset, exact byte range, compressed and uncompressed size, and CRC32.
- Range bytes fetched: 84,348,764, which is 2.6% of the whole zips. Validated PNG bytes kept: 84,908,473.
- License: CC BY-SA 4.0. The DSEC home page says: "This dataset is provided to you under the Creative Commons Attribution-ShareAlike 4.0 International public license (CC BY-SA 4.0) ... Using the material for commercial purposes is allowed." `download.sh` re-checks this statement. The manifest records the attribution and the share-alike obligation.

## Shape and conversion

Each natural record is one ground-truth disparity map: one 1-channel 16-bit PNG member of a sequence zip, 640x480 = 307,200 values.

- **Selection.** Members are sorted by filename (which is timestamp order) and taken at indices `round(i*(n-1)/15)`, giving 16 per sequence. Sequences hold 118 to 1,442 maps.
- **Decoding.** Each member is raw-DEFLATE inflated and checked against its central-directory CRC32 and size. The PNG IHDR must be 640x480, 16-bit, grey, non-interlaced. The IDAT chunks are concatenated, zlib-inflated and unfiltered; the real data uses only the Sub filter.
- **Output.** Big-endian samples are written unchanged as little-endian uint16 in row-major `(y, x)` order. There is no /256 float conversion and no remap.
- **Excluded.** The 1440x1080 `disparity_image` maps (a different frame and baseline), optical flow, events, images and the test split.

Code 0 is the source's documented "no ground truth" marker: sky, upper image, occlusions and beyond LiDAR range. It is kept in place. It covers 81.6% of pixels, which is what triggered the fill warning; it is justified as native semi-dense ground-truth structure.

## Accepted output

- Primary samples: 656, from 41 sequences × 16 maps
- Primary values: 201,523,200
- Primary bytes: 403,046,400
- Sample size: 307,200 values (614,400 bytes) each
- Valid (nonzero) pixels: 37,044,214 (18.38%). Per map: min 4.8%, median 18.0%, max 35.0%. No map is under 1% valid.
- Valid codes: 1746 to 19699 (disparity about 6.8 to 77 px). 100% of valid codes are ≥256.
- Aggregate decoded SHA-256, samples concatenated in index order: `797f0fb70a1b7a3e506a396d566b8e52d245a7350ef2417483d661bb34bb339c`

## Judge checks

- **gate.py.** I re-ran `python3 tools/autocollect/gate.py staging/dsec_lidar_gt_event_disparity_u16`: PASS, no warnings.
- **verify.sh.** I re-ran `bash staging/dsec_lidar_gt_event_disparity_u16/verify.sh`: it succeeded, re-decoding all 656 PNGs and byte-comparing them, with valid_fraction 0.183821. `build.sh` and its Python do no network I/O.
- **Independent decode.** I decoded 14 maps with my own decoder in `/tmp/autocollect/dsec_lidar_gt_event_disparity_u16/`, written separately from `dsec_zip.py`: 12 random picks plus the first and last. All 14 matched the stored samples byte for byte. Every sampled row uses filter type 1.
- **Population statistics.** There are no exact duplicates across the 656 maps. Consecutive maps in a sequence share at most 0.3% of valid pixel values exactly, so none are near duplicates. Disparity falls off smoothly with distance, from 7 px (5.6% of valid pixels) to 76 px. The fractional low byte covers all 256 values roughly evenly, so the 1/256 px lattice is genuine and the 16-bit width is honest. Valid pixels sit mostly in the middle third of the image (37.7% valid there, against 13.2% in the top third and 4.3% in the bottom third).
- **Novelty.** `novelty.py --terms` found no DSEC or `ifi.uzh.ch` entry anywhere, and grepping the manifests for the host found none either. `--url` crashes in this environment with "Invalid IPv6 URL". `--type stereo_disparity_map` returns only Middlebury u8, and `--list-width 16` shows no KITTI-style disparity family.
- **Rights.** I read the licence text on the DSEC home page saved by `download.sh` and confirmed the data-format page's description (16-bit PNG, disp = I/256, 0 = invalid). No credentials or personal data.
- **Strict v2.** STRONG, best_bf 8.20, top op `zl.sparse_num`, gap_pct +3.66, no redundant or sibling series, no interleave warnings. The fill warning on value 0 is justified as the source's native invalid marker.
