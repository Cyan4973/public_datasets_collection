# Boreas (UTIAS ASRL, Toronto Dec 2024) Aeva Aeries II 4-D FMCW Lidar Per-Point Calibrated Reflectivity, Native Float32

- Candidate id: `boreas_aeva_fmcw_lidar_reflectivity_f32`
- Width: float32
- Quantity: Per-point calibrated target reflectivity reported by the Aeva Aeries II frequency-modulated continuous-wave (coherent, 4-D) lidar. It is field 7 of each 40-byte point record [x, y, z, radial_velocity, intensity, signal_quality, reflectivity, time (8 x f32), point_flags (f64)], documented in pyboreas utils.load_lidar.
- Source: https://registry.opendata.aws/boreas/
- Resources: https://boreas.s3.amazonaws.com/?list-type=2&prefix=boreas-2024-12-04-12-08/aeva/, https://boreas.s3.amazonaws.com/boreas-2024-12-04-12-08/aeva/1733332125500164.bin, https://boreas.s3.amazonaws.com/boreas-2024-12-23-16-27/aeva/1734989327800265.bin, https://raw.githubusercontent.com/utiasASRL/pyboreas/master/pyboreas/utils/utils.py, https://raw.githubusercontent.com/utiasASRL/pyboreas/master/DATA_LICENSE.md
- License: CC-BY-4.0
- License evidence: https://raw.githubusercontent.com/utiasASRL/pyboreas/master/DATA_LICENSE.md
- License quote: The Boreas and Boreas Road Trip datasets are licensed under a Creative Commons Attribution 4.0 International Public License ("CC BY 4.0").
- Natural record: One complete Aeva frame file (10 Hz sweep, about 75k-126k points, 3-5 MB) reduced to its reflectivity array in native point order. Suggested selection: 6 evenly spaced frames from each of the ~29 Dec-2024 drive sequences with an aeva/ folder (boreas-2024-12-03-10-24 ... boreas-2024-12-23-17-18). Exclude the -aeva-lidar-calib sequence and the 2022-08 'aeva_without_intensity' sequences, which have a different record layout.
- Estimated samples: 174
- Estimated primary values: 18,000,000
- Estimated download bytes: 720,000,000
- Estimated primary bytes: 72,000,000
- Decode path: curl each pinned .bin over anonymous HTTPS (one-byte range GET verified: HTTP 206). Check file size % 40 == 0. struct.unpack_from('<8fd', buf, 40*i)[6] per point gives the reflectivity, emitted as float32 LE unchanged. Frame lists come from S3 ListObjectsV2 with continuation tokens (sequence 2024-12-04-12-08 has 5,929 frames, 2024-12-23-16-27 has 9,531).
- Novelty kind: new_source
- Measurement type: laser_range
- Instrument line: Aeva Aeries II 4-D FMCW coherent lidar (vehicle roof, Boreas)
- Archive collection: aws_opendata_boreas
- Novelty evidence: novelty.py --url https://boreas.s3.amazonaws.com/ --terms aeva FMCW reflectivity: same host only, 1 recipe (boreas_velodyne_alpha_prime_intensity_u8). That recipe explicitly excluded the 2022+ Aeva-era sequences and took a different sensor (Velodyne time-of-flight) and field (u8 intensity). Reflectivity matches elsewhere are all u8/u16 codes (livox_mid360 u8, NEXRAD) or unrelated (radar animal eta). No local or downstream family carries a coherent FMCW lidar or a float lidar reflectivity. Local 32-bit lidar families are geometry only: goose VLS-128 xyz f32, LAS X/Y/Z i32, Hokuyo ranges.
- Homogeneity: One sensor unit (the single Aeva Aeries II on the Boreas vehicle), one firmware/export layout (40-byte records, Dec 2024 campaign only), one field and unit. Geometry fields x/y/z (already covered by goose xyz) and the fixed-point radial velocity/intensity/signal-quality fields are excluded.
- Risks: (1) Extraction ratio is about 10% (reflectivity is 4 of 40 bytes per point). Absolute kept signal is about 70 MB, and no leaner source exists. (2) Reflectivity has a heavy retroreflector tail (max about 24,784 against a typical 1-40), so zlsim distance to other heavy-tailed f32 families is unproven. (3) Snow and winter scenes may show regime shifts across sequences, though all are one sensor and campaign. (4) Rejected sibling fields: radial_velocity lies on a 1/256 m/s lattice (374-1,153 distinct per 20-40k points), and intensity/signal_quality hold about 100 distinct values. Do not include them.
- Probe evidence: Range GET of the first 1.6 MB of 2024-12-04-12-08/aeva/1733332125500164.bin (5,039,520 B = 125,988 points): reflectivity 0.514-146.1, 27,493 distinct of 40,000, no zeros. Moving-vehicle frame 2024-12-23-16-27/aeva/1734989327800265.bin, bytes 1,000,000-1,799,999: reflectivity 0.629-24,783.7, 16,516 distinct of 20,000, exponents spread over 127-140. Same frames: radial_velocity on a 0.00390625 lattice (hollow), intensity 99 distinct. Bucket listing shows aeva/ in 30 boreas-2024-12-* prefixes. DATA_LICENSE.md fetched live.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_222338_455498.jsonl`).
