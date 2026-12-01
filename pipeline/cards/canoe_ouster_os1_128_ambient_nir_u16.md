# CANOE Aquatic-Navigation Dataset (UTIAS ASRL, Ontario lake/reservoir, Aug 2025): Ouster OS1-128 LiDAR Per-Scan Ambient Near-Infrared Field (full 128x1024 grid per 10 Hz scan), Native UInt16

- Candidate id: `canoe_ouster_os1_128_ambient_nir_u16`
- Width: uint16
- Quantity: Ouster OS1-128 passive ambient near-infrared photon signal (the 'ambient' uint16 field per lidar pixel, measured while the laser is not firing), one value per beam x azimuth cell of each 10 Hz revolution, in stored point order
- Source: https://registry.opendata.aws/canoe/
- Resources: https://canoe-data.s3.us-west-2.amazonaws.com/?list-type=2&delimiter=/, https://canoe-data.s3.us-west-2.amazonaws.com/canoe-2025-08-20-16-07/lidar/1755706569345936.bin, https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_REFERENCE.md
- License: CC BY 4.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/canoe.yaml
- License quote: License: "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode)"
- Natural record: One lidar scan file <timestamp>.bin = one 10 Hz revolution: exactly 131,072 points (128 beams x 1024 azimuths, constant 4,980,736-byte files) of a packed record (x,y,z float64; intensity uint16; timestamp uint64; reflectivity uint16; ambient uint16). One sample = the 131,072 ambient values of one scan.
- Estimated samples: 400
- Estimated primary values: 52,428,800
- Estimated download bytes: 1,992,294,400
- Estimated primary bytes: 104,857,600
- Decode path: Pure stdlib: for each pinned .bin (size must equal 4,980,736 = 131072*38), unpack '<dddHQHH' records (or slice ambient at byte offset 34 of each 38-byte record) and emit the ambient uint16 values little-endian in file point order. Pin file list (50 scans spaced evenly in time per sequence across the 8 sequences under s3://canoe-data, all anonymous HTTPS), sizes and SHA-256. Verify: length, no all-zero scan, ambient range sane.
- Novelty kind: new_quantity
- Measurement type: lidar_ambient_nir_image
- Instrument line: Ouster OS1-128 digital lidar (865 nm, 128 beams, 1024x10 Hz) on UTIAS CANOE survey boat
- Archive collection: aws_open_data_canoe
- Novelty evidence: novelty.py --url canoe-data: only same-host match is canoe_oculus_m3000d_imaging_sonar_polar_u8 (different instrument and files: sonar PNGs). No local or downstream family has lidar ambient-NIR imagery. The only prior attempt at this quantity, hf_durlar_ouster_os1_128_ambient_nir_u16, was BLOCKED solely for conflicting license terms after a clean build with zlsim STRONG, so the material is unrepresented and statistically distinct. Existing laser_range families are aerial intensity/scan-angle/XYZ fields, not passive ambient NIR. --type lidar_ambient_nir_image: 0 matches.
- Homogeneity: Single sensor (one OS1-128 on one boat), single field (ambient), fixed 128x1024 grid, same firmware/config (10 Hz, 1024 az, strongest return), all 8 sequences recorded 2025-08-20..28 in daylight (11:31-19:16 local). Keep only ambient; do not mix intensity/reflectivity into the series.
- Risks: Download-to-kept ratio ~5% (points interleave fields, no projection possible); 400 scans = ~2.0 GB, can drop to ~300 scans if the cap is tight. Consecutive scans are near-duplicates, so spread the scans evenly in time. Stored point order (beam-major vs column-major, staggered vs destaggered) must be documented from the data, not assumed. No-return pixels have zero xyz but still carry valid ambient (seen in probe), so do not filter by xyz. Reflectivity is 87% zero with max 123 and intensity is at most 450, so exclude both as hollow 16-bit.
- Probe evidence: Anonymous S3 listing works. Sequence scan counts: canoe-2025-08-20-16-07 62,460; canoe-2025-08-21-19-16 720; canoe-2025-08-28-16-15 13,640 (8 sequences total). All lidar files are 4,980,736 bytes. Range GET of the first 1,064,000 bytes of 1755706569345936.bin decoded 28,000 records with '<dddHQHH': ambient min 1654, max 29734, 12,297 distinct, 0% zeros, zlib ratio 0.934, smooth along the beam (11777, 13555, 15482, ...); intensity 1..450; reflectivity 0..123 with 86.7% zeros.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_173858_603922.jsonl`).
