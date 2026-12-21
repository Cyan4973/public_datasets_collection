# Boreas Autonomous-Driving Dataset (UTIAS ASRL, CC BY 4.0): ROS Host-Clock Receipt Timestamps of the 100 Hz Applanix POS LV GNSS/INS Message Stream (ros_and_gps_time.csv 'ROS Time', ns since Unix epoch, OS-scheduling jitter), One Sequence per Sample, Native Int64

- Candidate id: `boreas_applanix_ros_receipt_time_ns_i64`
- Width: int64
- Quantity: The 'ROS Time' column of applanix/ros_and_gps_time.csv: the integer nanosecond ROS wall-clock time at which the logging host received each Applanix navigation message. Nominal period is 10 ms. Measured jitter: std about 1.17 ms, delta range 4.5-20.3 ms, no ns lattice. The paired GPS Time column is an exact 0.01 s float grid and is not emitted.
- Source: https://registry.opendata.aws/boreas/
- Resources: https://boreas.s3.amazonaws.com/?list-type=2&delimiter=/, https://boreas.s3.amazonaws.com/boreas-2021-09-02-11-42/applanix/ros_and_gps_time.csv, https://raw.githubusercontent.com/utiasASRL/pyboreas/master/DATA_LICENSE.md
- License: CC-BY-4.0
- License evidence: https://raw.githubusercontent.com/utiasASRL/pyboreas/master/DATA_LICENSE.md
- License quote: The Boreas and Boreas Road Trip datasets are licensed under a Creative Commons Attribution 4.0 International Public License ("CC BY 4.0").
- Natural record: One Boreas sequence's ros_and_gps_time.csv. This file exists in 34 sequences: 2020-11-26 through 2021-11-23 plus four 2022-08-05 runs. One int64 per row, in file order.
- Estimated samples: 34
- Estimated primary values: 3,400,000
- Estimated download bytes: 127,679,359
- Estimated primary bytes: 27,000,000
- Decode path: List each sequence's applanix/ prefix via the S3 ListObjectsV2 XML. curl the 34 ros_and_gps_time.csv files anonymously from boreas.s3.amazonaws.com (127.7 MB total), pinning size and ETag. Check the header 'ROS Time,GPS Time', int() the first field of each row, require non-decreasing values in the 1.5e18-1.8e18 range, and write struct '<q'. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: middleware_message_receipt_timestamp
- Instrument line: Applanix POS LV GNSS/INS logged by ROS on the Boreas test vehicle
- Archive collection: Boreas s3://boreas (AWS Open Data, UTIAS ASRL)
- Novelty evidence: novelty.py shows Boreas only at other widths and quantities (velodyne intensity u8, aeva reflectivity f32) and a screened-out SBET f64 candidate (rights since resolved, different quantity). The vocabulary has no host-receipt or middleware timestamp type. Existing 64-bit time families are Poisson or bursty event arrivals (lightning, cosmic-ray triggers, BGP updates, DAVIS events, photon tags) or regular science clocks. A near-periodic sensor stream timestamped by a non-real-time OS (10 ms carrier plus about 1 ms scheduling jitter) is a different statistical process.
- Homogeneity: One vehicle, one Applanix POS LV unit, one message stream, one logging stack, one unit (ns) and no lattice. All 34 files share the header and about 10 ms cadence.
- Risks: (1) Strict v2: timestamp families are a crowded region, so fdist may land near other epoch-ns streams despite the different process. Raw compression is zlib 1.77x and xz 2.11x. (2) Modest volume: 34 samples and about 27 MB primary. (3) Borderline genuineness. Host receipt times are a real timing measurement, but a judge could view a periodic receipt clock as low-information. (4) The newer 2024-25 sequences lack this file, so the population is fixed at 34.
- Probe evidence: The bucket listing gave 126 sequences. A per-sequence applanix/ listing found ros_and_gps_time.csv in 34 of them, totalling 127,679,359 bytes. A one-byte range GET on boreas-2020-11-26-13-58/applanix/ros_and_gps_time.csv returned 200. A 400 KB slice of boreas-2021-09-02-11-42 had 10,362 rows: median delta 10,001,270 ns, min 4,520,529, max 20,312,637, std 1,174,844; last-3-digit residues spread; zlib 1.77x and xz 2.11x as packed int64. DATA_LICENSE.md was fetched live with the CC BY 4.0 sentence.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_64bit/scout.20261221_093215_076460.jsonl`).
