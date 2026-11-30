# PhysioNet BIG IDEAs Lab Glycemic Variability & Wearable Data (v1.1.2): Empatica E4 Wrist Electrodermal Activity (Skin Conductance, µS, 4 Hz) Multi-Day Free-Living Records, Float32

- Candidate id: `physionet_bigideas_e4_eda_f32`
- Width: float32
- Quantity: Electrodermal activity / skin conductance in microsiemens from the Empatica E4 wrist sensor (silver-plated electrodes, 4 Hz). One continuous, roughly 8-10 day free-living recording per participant.
- Source: https://physionet.org/content/big-ideas-glycemic-wearable/1.1.2/
- Resources: https://physionet-open.s3.amazonaws.com/big-ideas-glycemic-wearable/1.1.2/001/EDA_001.csv, https://physionet-open.s3.amazonaws.com/?list-type=2&prefix=big-ideas-glycemic-wearable/1.1.2/, https://physionet.org/files/big-ideas-glycemic-wearable/1.1.2/SHA256SUMS.txt
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/big-ideas-glycemic-wearable/view-license/1.1.2/
- License quote: License: Open Data Commons Attribution License v1.0 — "Anyone can access the files, as long as they conform to the terms of the specified license."
- Natural record: One participant's EDA_<id>.csv: the complete multi-day E4 EDA recording at 4 Hz. Two columns, datetime and eda; the eda column is emitted as one float32 series. The 16 participant directories are 001-016.
- Estimated samples: 16
- Estimated primary values: 39,000,000
- Estimated download bytes: 1,380,660,000
- Estimated primary bytes: 156,000,000
- Decode path: Fetch with curl from physionet-open S3. Parse with stdlib csv or line split: skip the header 'datetime, eda' and take float(field 2) to struct-pack '<f'. File sizes and SHA256 are pinned from SHA256SUMS.txt. No missing-value sentinel was seen; 0.0 appears at device start, so keep values as recorded and document it. Optional auxiliary: the timestamp is regular at 4 Hz, so only the start time needs to be stored.
- Novelty kind: new_quantity
- Measurement type: electrodermal_activity
- Instrument line: Empatica E4 wristband EDA (skin conductance) sensor
- Archive collection: physionet.org/big-ideas-glycemic-wearable
- Novelty evidence: novelty.py --terms electrodermal / 'skin conductance' / big-ideas / glycemic found no match in recipes, registry, ledger or downstream. --type electrodermal_activity returned 0 and --archive physionet.org/big-ideas-glycemic-wearable returned 0. The URL check matched only the PhysioNet host (other projects). The only Empatica E4 family is physionet_wearable_exam_stress_e4_acc_i8, which is accelerometer counts from a different PhysioNet project. No local family carries EDA at any width.
- Homogeneity: Single device model (Empatica E4), single sensor, unit µS at 4 Hz. One study protocol: Duke, 16 adults aged 35-65, free-living wear. One series only. TEMP/BVP/ACC/HR from the same release are deliberately excluded.
- Risks: (1) E4 EDA is ADC-derived. The mid-file probe shows several value gaps (0.001281, 0.001014, 0.000267 µS), so values sit on a fine non-uniform lattice. A judge could call it a coarse quantity in a float, but the float µS published in the CSV is the native representation. (2) The download is about 1.38 GB of CSV for about 156 MB kept. If that exceeds the per-candidate cap, take a prefix of participants (each file is 61-106 MB). (3) Slow, smooth series with long flat or near-zero stretches could compress like other smooth sensor families. The byte gate decides.
- Probe evidence: The license page shows 'Open Data Commons Attribution License v1.0'. The S3 listing returned the sizes of all 16 EDA files (60.9-106.3 MB, total 1.38 GB). HEAD on EDA_001.csv: 302 to physionet-open S3, then 200 with Content-Length 93,682,685. A range GET of the head shows 'datetime, eda' / '2020-02-13 15:28:50.250,0.001281'. A mid-file range on EDA_005 parsed 5,514 rows, min 0.0, max 1.299 µS, 1,145 distinct values, about 35.3 bytes per row.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_021312_741736.jsonl`).
