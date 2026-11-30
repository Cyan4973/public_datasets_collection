# CANOE Aquatic-Navigation Dataset (UTIAS, Ontario 2025-08): Oculus M3000d 1.2 MHz Multibeam Forward-Looking Imaging-Sonar Polar Frames (512 beams x 378 range bins), Native 8-bit, UInt8

- Candidate id: `canoe_oculus_m3000d_imaging_sonar_polar_u8`
- Width: uint8
- Quantity: Backscattered acoustic echo intensity per beam and range bin from a 1.2 MHz multibeam forward-looking imaging sonar (130-degree fan, 30 m range, about 14 Hz). These are native 8-bit codes on the sonar's nonlinear gain ladder.
- Source: https://registry.opendata.aws/canoe/
- Resources: https://canoe-data.s3.us-west-2.amazonaws.com/?list-type=2&delimiter=/, https://canoe-data.s3.us-west-2.amazonaws.com/canoe-2025-08-20-18-07/sonar/1755713388034898.png, https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_LICENSE.md, https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_REFERENCE.md
- License: CC BY 4.0
- License evidence: https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_LICENSE.md
- License quote: The CANOE dataset is licensed under a Creative Commons Attribution 4.0 International Public License ("CC BY 4.0").
- Natural record: One sonar frame: an 8-bit grayscale PNG of 512 beams x 380 rows. Rows 0-1 hold the int16 encoder and are auxiliary. Rows 2-379 give 378 x 512 = 193,536 primary uint8 values.
- Estimated samples: 640
- Estimated primary values: 123,863,040
- Estimated download bytes: 50,000,000
- Estimated primary bytes: 123,863,040
- Decode path: curl each pinned PNG (about 77 KB) from s3://canoe-data over HTTPS. Decode with pure-stdlib PNG (zlib plus unfiltering; 8-bit grayscale; verified on 3 frames). Drop the first 2 rows and emit the remaining 378x512 bytes as uint8.
- Novelty kind: new_modality
- Measurement type: imaging_sonar_frame
- Instrument line: oculus_m3000d_multibeam_imaging_sonar
- Archive collection: canoe-data.s3.us-west-2.amazonaws.com
- Novelty evidence: No imaging-sonar family exists at any width; the vocabulary has only sidescan_sonar u16 and water_column_backscatter. novelty.py finds no URL, recipe or registry matches. zlsim feature distances on 3 frames from 3 sequences: 0.102, 0.084 and 0.078. The same dataset's sidescan probed at 0.030-0.035 and was dropped.
- Homogeneity: One unit and one configuration (1.2 MHz, 512 beams, 378 bins, 30 m). IHDR is 512x380 in all 5 checked sequences. Spread about 80 frames per sequence across 8 sequences, spaced at least 10 s apart.
- Risks: Operator gain may vary by sequence. Saturation at 254 reached about 5.6% in one frame. It is a young dataset that may add sequences, so keys and sizes should be pinned. Same lab as Boreas, but a different archive and physics.
- Probe evidence: A 1-byte range GET returned 206. The bucket has 8 sequence prefixes. Three decoded frames all show the 47/59/67/73/78/83 gain ladder. zlsim feature distances: 0.102, 0.084, 0.078. The license was fetched from pycanoe DATA_LICENSE.md.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_212805_727643.jsonl`).
