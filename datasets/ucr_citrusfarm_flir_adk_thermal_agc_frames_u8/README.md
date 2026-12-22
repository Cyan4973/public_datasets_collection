# CitrusFarm FLIR ADK thermal frames (8-bit AGC), UInt8

This recipe collects native 8-bit automatic-gain-controlled (AGC) longwave-infrared frames
(640x512, `mono8`) from the FLIR ADK camera of the **CitrusFarm** agricultural robotics dataset
(UC Riverside ARCS Lab). A Clearpath Jackal recorded them while driving citrus orchard rows at the UCR
Agricultural Experimental Station. The recipe takes one frame per evenly spaced bag chunk from all
8 ADK bags of the 7 sequences, and each sample is one frame, stored unchanged.

- Homepage: https://ucr-robotics.github.io/Citrus-Farm-Dataset/
- AWS Open Data: https://registry.opendata.aws/citrus-farm/ (bucket `ucr-robotics`, us-west-2, anonymous)
- Paper: H. Teng, Y. Wang, X. Song, K. Karydis, "Multimodal Dataset for Localization, Mapping and
  Crop Monitoring in Citrus Tree Farms", ISVC 2023, pp. 571-582.

## License and attribution (CC BY-SA 4.0)

The project page says: "CitrusFarm dataset is released under the Creative Commons
Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)." The AWS registry YAML
(`awslabs/open-data-registry/datasets/citrus-farm.yaml`) has
`License: Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0).`
`download.sh` re-fetches both documents and aborts if either statement is gone.

The attribution to keep with any redistribution is: *CitrusFarm dataset, ARCS Lab, University of
California Riverside (Hanzhe Teng, Yipeng Wang, Xiaoao Song, Konstantinos Karydis), CC BY-SA 4.0.*
Changes made: the recipe sub-samples frames (one per selected bag chunk) and extracts them from the
ROS bags as raw arrays. Pixel values are unchanged. **Share-alike:** derivatives must be distributed
under CC BY-SA 4.0.

## Source and selection

Each sequence directory holds one ADK bag (two for sequence 03), in ROS bag v2.0 format with
`compression=none`. Every bag has two connections, `/flir/adk/image_thermal` (`sensor_msgs/Image`)
and `/flir/adk/time_reference`, which is ignored. Thermal frames arrive at 10.0 Hz, 3 per chunk
of about 0.98 MB.

| seq | field | session | bag | size (B) | chunks | thermal msgs | frames kept |
|---|---|---|---|---|---|---|---|
| 01 | 13B | 2023-07-18 afternoon | adk_2023-07-18-14-26-48_0 | 4,218,931,465 | 4,288 | 12,862 | 165 |
| 02 | 13B | 2023-07-18 afternoon | adk_2023-07-18-14-51-21_0 | 1,458,690,850 | 1,483 | 4,447 | 57 |
| 03 | 13B | 2023-07-16 evening | adk_2023-07-16-19-17-20_0 | 4,247,468,830 | 4,317 | 12,949 | 166 |
| 03 | 13B | 2023-07-16 evening | adk_2023-07-16-19-38-56_1 | 1,353,398,367 | 1,376 | 4,126 | 53 |
| 04 | 13D | 2023-07-18 afternoon | adk_2023-07-18-14-25-34_0 | 2,523,097,173 | 2,564 | 7,692 | 99 |
| 05 | 13D | 2023-07-16 evening | adk_2023-07-16-17-05-13_0 | 2,490,623,872 | 2,531 | 7,593 | 97 |
| 06 | 14B | 2023-07-18 afternoon | adk_2023-07-18-14-29-35_0 | 991,926,383 | 1,008 | 3,024 | 39 |
| 07 | 14B | 2023-07-16 evening | adk_2023-07-16-18-31-19_0 | 3,325,420,303 | 3,380 | 10,138 | 130 |

The bags are pinned by Size and S3 ETag in `scripts/bags.tsv`, together with `index_pos`,
`chunk_count`, the thermal connection id (0 or 1 depending on the bag) and the thermal message count.

Selection never relies on file prefixes, only on each bag's own index:

1. `download.sh` range-GETs bytes 0..8191 of each bag. These hold the `#ROSBAG V2.0` magic and the op
   0x03 bag header record (4,096 bytes of header fields and padding plus two u32 lengths), from which
   it reads `index_pos`.
2. It range-GETs `index_pos..EOF`: the op 0x07 connection records and op 0x06 chunk-info records
   (`chunk_pos`, time range, per-connection counts), 2.6 MB over all bags.
3. Per bag it computes `n = max(1, round(chunk_count / 26))` and the targets
   `floor((k + 0.5) * chunk_count / n)`. Each target goes to the next unused chunk that holds thermal
   messages (in practice every chunk does). That gives about one frame every 7.8 s of driving, which
   avoids the near-duplicates of consecutive frames. The plan (806 ranges, 793,041,192 bytes) is
   pinned by SHA-256.
4. One curl fetches each range `chunk_pos..next_chunk_pos-1`. The range must be exactly one op 0x05
   chunk record plus its op 0x04 index records, and must hold a valid mono8 thermal frame.

## Conversion

For each selected chunk, the recipe walks the message records (op 0x02) and keeps those on the
thermal connection. It deserializes `sensor_msgs/Image` (header seq/stamp/frame_id, height, width,
encoding, is_bigendian, step, data). It asserts `mono8`, 512x640, step 640, `is_bigendian=0` and
327,680 data bytes, then writes the data array unchanged as
`samples/<id>/adk_thermal_agc_u8/<seq>_<bag stem>_c<chunk:05d>.u8` (row-major, 512 rows x 640 columns).

Degenerate frames, such as Boson flat-field-correction shutter frames, are not emitted. A frame is
degenerate when it has fewer than 64 distinct levels, its mode exceeds 50% of the pixels, or
max-min < 64. In that case the next frame of the same chunk is used. A chunk with only degenerate
frames is skipped and logged, and more than 8 such chunks is fatal. No frame among the 32 probed and
11 test-built ones was degenerate. Over 43 probe frames, distinct levels ranged from 200 to 220, H0
from 7.0 to 7.5 bits, and zlib reached about 1.35-1.7x.

## Homogeneity

There is one camera (FLIR ADK, Boson-based LWIR core), one driver output (8-bit AGC `mono8`), one
resolution and one robot. The AGC maps every frame onto the full 0..255 range with a comb-like
histogram: at most about 220 of 256 levels are used, and the minimum is near 0 and the maximum 255.
The afternoon (07-18) and evening (07-16) runs show the same regime, with whole-session entropy 7.54
vs 7.55 bits and means of 127 vs 140 in the test build. `build_stats.json` records per-session
histograms so the judge can check this on the full output. Radiometric 16-bit counts are not
available from this source and are not mixed in.

## Outputs

- Primary series `adk_thermal_agc_u8`: 806 samples x 327,680 bytes = 264,110,080 bytes.
- `index/<id>/samples.jsonl`: one row per frame, with the required fields plus sequence, bag, chunk
  index/pos, frame_in_chunk, image header seq/stamp, bag time, distinct levels, mode fraction,
  min/max/mean, entropy and SHA-256.
- `filtered/<id>/build_stats.json`: per-sequence counts, skipped frames, session histograms and the
  mean absolute difference between consecutive selected frames of a bag (near-duplicate check).

## Scripts

- `download.sh` covers the listing pins, license evidence, bag heads and index tails, the pinned plan and
  the chunk ranges. It is resumable, since valid ranges are skipped on re-runs. It uses curl with
  `--retry` and stall-based limits and has no `--max-time` on bulk transfers.
- `build.sh` runs the parser self-test on a synthetic bag, including a simulated FFC frame, misaligned
  and truncated ranges, and `mono16`. It then recomputes the plan, checks it against `plan.tsv`, and
  emits the samples, index and stats.
- `verify.sh` re-parses heads, tails and chunks with its own record walker, without importing the build
  parser. It recomputes the selection and the degenerate rule and compares every sample byte for byte.
  It rejects constant frames, byte-identical duplicates and stray files, and checks that all 7
  sequences and all 8 bags are present and that the manifest totals match.

## Novelty

This is a new source (ucr-robotics) and the first 8-bit AGC thermal family. The only local thermal
family is radiometric 16-bit (`zenodo_flir_vue_iceberg_thermal_u16`). Strict v2
(`tools/autocollect/strict_v2.py gate`) on the full 806-frame build gave verdict OK, with no sibling,
fill or interleave warnings. Own best_bf is 1.991 (top op `zl.range_pack`) and the production gap
is -5.05%. Nearest families:

| family | fdist | d_bf | c_top3 | gap |
|---|---|---|---|---|
| `bia_sbiad4278_remoscope_whole_blood_brightfield_u8` | 0.180 | 3.6% | 16.5% | -9.15% |
| `zenodo_nordif_ebsd_kikuchi_patterns_u8` | 0.210 | 0.4% | 12.4% | 0.0% |
| TR OOD `ebsd_kikuchi_pattern_u8` | 0.211 | 2.6% | 6.0% | -0.67% |
| `dandi_000718_miniscope_v4_onephoton_raw_frames_u8` | 0.215 | 2.9% | 4.3% | -4.95% |

Only the fdist criterion keeps the DANDI miniscope pair apart: its d_bf, c_top3 and gap would all
qualify as a clone. Compression-wise, this family behaves like other 8-bit camera imagery.
