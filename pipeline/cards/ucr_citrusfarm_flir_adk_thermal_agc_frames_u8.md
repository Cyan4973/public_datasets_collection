# CitrusFarm Agricultural Robotics Dataset (UC Riverside ARCS Lab, AWS Open Data ucr-robotics, CC BY-SA 4.0): FLIR ADK Longwave-Infrared Thermal Camera Frames as Native 8-bit AGC Output (ROS sensor_msgs/Image on /flir/adk/image_thermal, encoding mono8, 640x512), Clearpath Jackal Driving Citrus Orchard Rows, One Frame per Sample, Frames from Evenly Spaced Bag Chunks of All 8 ADK Bags of the 7 Sequences (2023-07-16 evening and 2023-07-18 afternoon), UInt8

- Candidate id: `ucr_citrusfarm_flir_adk_thermal_agc_frames_u8`
- Width: uint8
- Quantity: Per-pixel 8-bit automatic-gain-controlled LWIR thermal image intensity
- Source: https://registry.opendata.aws/citrus-farm/
- Resources: https://ucr-robotics.s3.us-west-2.amazonaws.com/?list-type=2&prefix=citrus-farm-dataset/, https://ucr-robotics.s3.us-west-2.amazonaws.com/citrus-farm-dataset/01_13B_Jackal/adk_2023-07-18-14-26-48_0.bag, https://ucr-robotics.s3.us-west-2.amazonaws.com/citrus-farm-dataset/07_14B_Jackal/adk_2023-07-16-18-31-19_0.bag, https://ucr-robotics.github.io/Citrus-Farm-Dataset/, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/citrus-farm.yaml
- License: CC BY-SA 4.0
- License evidence: https://ucr-robotics.github.io/Citrus-Farm-Dataset/
- License quote: CitrusFarm dataset is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0).
- Natural record: One thermal image message (640x512 mono8 = 327,680 values) of the /flir/adk/image_thermal topic
- Estimated samples: 800
- Estimated primary values: 262,144,000
- Estimated download bytes: 820,000,000
- Estimated primary bytes: 262,144,000
- Decode path: ROS bag v2.0 with compression=none. (1) Range-GET the 4 KB bag header (op 0x03) to read index_pos. (2) Range-GET index_pos..EOF, about 0.5 MB, and parse the connection records (op 7) and chunk-info records (op 6, chunk_pos). (3) Range-GET about 100 evenly spaced chunks per bag, each about 1 MB holding about 3 image messages. (4) Parse the message records (op 2) in each chunk. Decode sensor_msgs/Image: header seq/stamp/frame_id, then height u32, width u32, encoding string, is_bigendian u8, step u32, data uint8[]. Assert mono8, 640x512, step 640, then emit the first image of each chunk unchanged. Pure stdlib.
- Novelty kind: new_source
- Measurement type: thermal_camera_image
- Instrument line: flir_adk_boson_lwir_thermal_camera_agc8
- Archive collection: ucr-robotics.s3.us-west-2.amazonaws.com
- Novelty evidence: novelty.py --terms citrusfarm / 'flir adk' / ucr-robotics: no match. measurement_type thermal_camera_image exists only at 16 bits (zenodo_flir_vue_iceberg_thermal_u16, radiometric counts). No 8-bit AGC thermal family exists, and no ucr-robotics archive. Strict v2 feature probe: 13 real decoded frames from 5 chunks spread across bag 01 vs the 744-family 8-bit library. Nearest fdist was 0.184 (bia_sbiad4278 Remoscope brightfield), then 0.211 (DANDI miniscope), 0.218 (EBSD Kikuchi). All are above the 0.15 clone threshold. Registry: zenodo_radiometric_thermal_u16 was blocked because the payloads were 8-bit; that supports, rather than conflicts with, an honest 8-bit thermal family.
- Homogeneity: One camera (FLIR ADK, Boson-based LWIR), one driver output (8-bit AGC mono8), one resolution and one robot. The frames span 7 orchard sequences in 3 fields, afternoon and evening. AGC gives a flattened, comb-like histogram (219 of 256 levels used, H0 about 7.5 bits, zlib about 1.44x), a display-mapped regime distinct from radiometric 16-bit counts. Only the thermal topic is used; the second connection (/flir/adk/time_reference) is ignored.
- Risks: The fdist margin (0.184) is modest and was measured on one sequence; spreading over all sequences could move it toward the image cluster (Remoscope, miniscope). This is the main Strict v2 risk. The frames are camera images (8-bit grayscale), which the campaign generally disfavours; the case for it rests on the AGC/LWIR regime. Share-alike license. Consecutive frames are near-duplicates, so take one frame per evenly spaced chunk, not runs. ADK bag sizes range from 0.99 to 4.25 GB, so selection must use the bag index rather than prefixes.
- Probe evidence: Bag header parsed: ROSBAG V2.0, chunk_count 4288, conn_count 2, index_pos 4218396292, compression none. Index tail fetched (op 6 chunk infos). 4 mid-file chunks fetched, about 1 MB each. Decoded frames: mono8, h 512, w 640, step 640, values 0..255, 219 distinct, H0 7.48 bits, zlib 1.44x. All 8 ADK bags were listed: 01 4.22 GB, 02 1.46 GB, 03 4.25+1.35 GB, 04 2.52 GB, 05 2.49 GB, 06 0.99 GB, 07 3.33 GB. One-byte range GET on the bag-07 file returned 206. CC BY-SA 4.0 is confirmed on the project page and in the AWS registry yaml.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_8bit/scout.20261222_123534_474195.jsonl`).
