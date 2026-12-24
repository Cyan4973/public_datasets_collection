# PhysioNet BIG IDEAs Lab Glycemic Variability and Wearable Device Data 1.1.2 (Duke, ODC-By 1.0): Empatica E4 Wristband PPG-Derived Inter-Beat Intervals (IBI_NNN.csv 'ibi' column, seconds; low-cardinality lattice near k x 1/64 s written as pandas float64 repr, e.g. 0.8750399999999999), Every Detected Beat in File Order, One Participant's 8-10 Day Free-Living Record per Sample (16 participants), Float64

- Candidate id: `physionet_bigideas_e4_interbeat_interval_f64`
- Width: float64
- Quantity: Inter-beat interval (s) between successive heartbeats detected by the Empatica E4 from its wrist photoplethysmogram (BVP), as published in IBI_NNN.csv column 2
- Source: https://physionet.org/content/big-ideas-glycemic-wearable/1.1.2/
- Resources: https://physionet-open.s3.amazonaws.com/big-ideas-glycemic-wearable/1.1.2/001/IBI_001.csv, https://physionet-open.s3.amazonaws.com/big-ideas-glycemic-wearable/1.1.2/SHA256SUMS.txt, https://physionet.org/files/big-ideas-glycemic-wearable/1.1.2/
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/big-ideas-glycemic-wearable/view-license/1.1.2/
- License quote: Open Data Commons Attribution License (ODC-By) v1.0 (project page: 'License (for files): Open Data Commons Attribution License v1.0'; 'Anyone can access the files, as long as they conform to the terms of the specified license.')
- Natural record: One participant's complete IBI_NNN.csv (all beats detected over the 8-10 day free-living E4 wear period), values in file order; 16 participants 001-016
- Estimated samples: 16
- Estimated primary values: 4,100,000
- Estimated download bytes: 164,652,107
- Estimated primary bytes: 33,000,000
- Decode path: curl the 16 pinned IBI_NNN.csv files (sizes from HEAD: 6.6-18.7 MB each, 164,652,107 bytes total; SHA256 from SHA256SUMS.txt). Python stdlib: skip the header 'datetime, ibi', split each line on ',', and float() the second field. No trimming or gap fill, and the datetime column is dropped (or kept as auxiliary). Pack as little-endian float64 with struct, so each published double is stored bit-exactly.
- Novelty kind: new_quantity
- Measurement type: wrist_ppg_interbeat_interval
- Instrument line: Empatica E4 wristband (PPG/BVP-derived IBI)
- Archive collection: PhysioNet
- Novelty evidence: novelty.py --terms big-ideas-glycemic-wearable IBI_ matches only physionet_bigideas_e4_eda_f32 (32-bit, EDA_NNN.csv skin conductance: a different file and quantity from the same release). No IBI, inter-beat or wrist-PPG-interval family exists in datasets/, staging, the registry, the ledger or downstream. The vocabulary has heartbeat_rr_interval only as physionet_rr_healthy_holter_intervals_u16 (16-bit Holter ECG RR in integer ms), so --type wrist_ppg_interbeat_interval returns 0 matches. The candidate id is absent from datasets/, staging/, attempts/dataset_status.tsv and pipeline/candidates.tsv.
- Homogeneity: Single device model (Empatica E4), a single algorithm (on-device/E4 Connect IBI detection from the 64 Hz BVP), a single unit (seconds) and a single release and export pipeline (pandas CSV written by the BIG IDEAs Lab). Every participant uses the same 1/64 s-based lattice. One scalar component per series, with no siblings. The HR, TEMP, BVP and ACC files are deliberately excluded.
- Risks: (1) Width honesty: 59-97% of values are exactly the nearest double to a 6-decimal number, and float32 round-trips 100% of them at 6 decimals. The sibling EDA file was accepted as f32 for that reason, so a judge may call f64 a widening mirror. Counterpoint: the published doubles carry f64 repr artifacts (e.g. 0.8750399999999999, f32-exact share 0%), and the corpus accepts many decimal-text-to-f64 families (MCS 3-decimal temperatures, wwPDB NOE 0.01 lattice, PhysioNet CoP and head-marker). (2) Strict v2: low-cardinality lattice f64 might sit near other lattice families (NIST gyro lattice, Cloudnet Doppler bins). IBI's random-walk ordering of about 50-80 distinct non-dyadic values should still differ. (3) Modest volume: about 33 MB, 16 samples (the whole source). (4) It shares a source release with an accepted 32-bit recipe, so it must be framed as a new quantity, not a new source.
- Probe evidence: HEAD on all 16 IBI files: 200, sizes summing to 164,652,107 bytes. A one-byte range GET on 007/IBI_007.csv returned 206. A 2 MB range of 005/IBI_005.csv gave 48,739 values in [0.3125, 1.2813] with 54 distinct values, the top value 0.8750399999999999 (4,383 occurrences), values/0.015625 of about 34.0015, 45.002, ... (a k x 0.0156255 lattice), f32-exact share 0.0, zlib 9.93x, xz 15.30x. A 1 MB range of 012/IBI_012.csv gave 26,954 values with 77 distinct, 97.1% of which are the nearest double to a 6-decimal number. The license page reads Open Data Commons Attribution License v1.0.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_64bit/scout.20261223_154548_003067.jsonl`).
