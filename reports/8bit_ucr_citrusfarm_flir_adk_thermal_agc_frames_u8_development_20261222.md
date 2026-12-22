# CitrusFarm FLIR ADK thermal AGC frames uint8 development

## Outcome

Accepted `ucr_citrusfarm_flir_adk_thermal_agc_frames_u8`. Each sample is one whole thermal image from the FLIR ADK longwave-infrared camera on the Clearpath Jackal of the CitrusFarm agricultural robotics dataset (UC Riverside ARCS Lab). The frames are the camera driver's own 8-bit output after automatic gain control (AGC), copied unchanged.

This is the first family from the `ucr-robotics` archive and the first 8-bit thermal-camera family, locally or downstream. The only other thermal-camera family is `zenodo_flir_vue_iceberg_thermal_u16`, which holds radiometric T-linear temperatures at 0.04 K per count; that is a different quantity at a different width. Novelty kind: `new_source`.

## Source and rights

- Source: AWS Open Data bucket `s3://ucr-robotics/citrus-farm-dataset` (us-west-2), read anonymously over HTTPS with byte ranges.
- Bags: all 8 ADK ROS1 bags of the 7 sequences, pinned in `scripts/bags.tsv` by Size, S3 ETag, `index_pos`, `chunk_count`, thermal connection id and thermal message count. Together they are 20,609,556,243 bytes holding 62,831 thermal messages.
- License: CC BY-SA 4.0. The project page says: "CitrusFarm dataset is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)". The AWS registry YAML (`datasets/citrus-farm.yaml`) has `License: Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0).` for the ARN `arn:aws:s3:::ucr-robotics/citrus-farm-dataset`. `download.sh` re-checks both statements. The manifest and README carry the attribution, the list of changes (frames sub-sampled and extracted, pixel values unchanged) and the share-alike notice.
- Citation: Teng, Wang, Song, Karydis, "Multimodal Dataset for Localization, Mapping and Crop Monitoring in Citrus Tree Farms", ISVC 2023, pp. 571-582.

## Shape and conversion

Each bag uses ROS bag v2.0 with `compression=none` and has two connections: `/flir/adk/image_thermal` (`sensor_msgs/Image`, md5 `060021388200f6f0f447d0fcd9c64743`) and `/flir/adk/time_reference`, which is ignored. Frames arrive at 10 Hz, 3 per chunk of about 0.98 MB.

Selection steps:

1. Range-GET each bag's 8 KB header and its index tail (`index_pos`..EOF, 2,625,116 bytes over all bags).
2. Per bag, take n = round(chunk_count/26) evenly spaced chunks.
3. Range-GET exactly those chunks: 806 ranges, 793,041,192 bytes. The plan is pinned by SHA-256 `cc8530b5…338e`.
4. From each chunk, emit the first non-degenerate thermal frame. A frame is degenerate when it has fewer than 64 levels, its mode exceeds 50%, or max−min < 64.

The `sensor_msgs/Image.data` array (mono8, 512x640, step 640, `is_bigendian` 0, 327,680 bytes) is written unchanged, row-major. Headers, ROS framing and the time-reference topic are not part of the primary series.

Every frame uses at most 220 of the 256 levels. The same 36 levels, one about every 7.1, never occur: the signature of a 16–235 video-range signal expanded to 0–255 before the data reached the bag. This is the source's own published byte representation, not a recipe remap.

## Accepted output

- Primary series `adk_thermal_agc_u8`, uint8, native_numeric, role primary
- Samples: 806, each 327,680 values (512 x 640)
- Primary values and bytes: 264,110,080
- Per sequence: 01=165, 02=57, 03=219 (166+53 from two bags), 04=99, 05=97, 06=39, 07=130
- Sessions: 2023-07-18 afternoon and 2023-07-16 evening. Whole-session entropy is 7.563 / 7.571 bits, and means are 128.6 / 139.8.
- Distinct levels per frame: min 178, median 217, max 220
- Degenerate frames skipped: 0. All-degenerate chunks: 0.
- Spacing between consecutive selected frames of a bag: 7.50–8.12 s. Their mean absolute difference: min 10.6, median 28.4, max 100.7.
- Download: 798,627,294 bytes (pinned chunk ranges plus index tails and metadata)
- Strict v2: verdict OK, best_bf 1.991 (top op `zl.range_pack`), production gap −5.05%. Nearest families:
  - `bia_sbiad4278_remoscope_whole_blood_brightfield_u8`: fdist 0.180, d_bf 3.6%, c_top3 16.5%
  - EBSD Kikuchi, local: fdist 0.210
  - EBSD Kikuchi, TR OOD: fdist 0.211
  - DANDI miniscope: fdist 0.215, d_bf 2.9%, c_top3 4.3%, gap −4.95%. Only fdist separates this one.
- Warnings: no redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` returns PASS with no warnings and widths [8].
- **verify.sh:** I ran it myself. It passed, reproducing the sample count, total bytes, per-sequence counts and level range above. It does not import the build parser, and it compares every sample byte for byte against a re-decode of the raw chunk ranges.
- **Offline build:** build.sh and verify.sh contain no network calls. The build checks the recomputed plan against the pinned `plan.tsv`.
- **Own decode:** a minimal ROS record walker of my own decoded samples 5, 300 and 700. Each equals thermal frame `frame_in_chunk` of its chunk, and the 3 frames of a chunk differ.
- **Bytes:** I inspected 10 frames from sequences 01, 03, 05 and 07.
  - Mean absolute difference is 3.4–4.4 at lag 1 and 3.7–5.5 at lag 640, against 26–58 at lag 320. This confirms row-major 640-wide frames.
  - Top rows are dark (cold sky) and bottom rows bright (warm ground).
  - All frames share the same 220-level comb.
  - Mode share is at most 5.5%; 0 and 255 together are under 0.2% of pixels.
- **Visual:** an 8-frame montage spanning the sequences shows real orchard LWIR scenes: tree rows, dirt road, power lines, a distant car. No identifiable people.
- **Near-duplicates:** I compared all 806 frames by coarse 8x10 block means. The closest pairs differ by 8.9–10.6 per pixel, so they are similar scenes, not duplicates. The minimum difference between consecutive frames of a bag is 10.6.
- **Homogeneity:** per-sequence medians are 7.36–7.43 bits of entropy and 216–219 levels, so one AGC regime holds across fields and sessions.
- **Rights:** I read the downloaded registry YAML and project page. A live re-fetch of the YAML shows the same CC BY-SA 4.0 line, and the registry ties it to the exact bucket ARN. No credentials appear in any script. There are 46 accepted CC-BY-SA precedents.
- **Novelty:**
  - `novelty.py` URL and term matches hit only this staging recipe. The tool's URL mode crashes on an unparsable URL in another recipe, so I ran it through a tolerant wrapper.
  - The `--type`, `--instrument` and `--archive` lookups find only the u16 FLIR T-linear family, plus nothing for the instrument and archive.
  - The downstream `transformer/source_data/u8` and the downstream registry have no 8-bit thermal-camera family.
- **Residual weakness, disclosed by the builder:** compression-wise this family sits near other 8-bit camera imagery. It is accepted because the measured four-criterion Strict v2 rule classifies it as novel, and the −5.05% production gap points to training headroom.
- **Minor:** the README's "Conversion" and "Homogeneity" paragraphs still quote some 43-frame probe and test-build numbers next to the full-build figures. This is cosmetic and labeled as probe data.
