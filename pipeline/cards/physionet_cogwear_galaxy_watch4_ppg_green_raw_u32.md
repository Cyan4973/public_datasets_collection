# PhysioNet CogWear (Consumer-Grade Wearables, ODbL 1.0): Samsung Galaxy Watch4 Wrist PPG Green-Channel Raw Photodiode ADC Counts (~25 Hz, ~22-bit, e.g. 2.03-2.24 million), One Session-Condition Recording per Sample, UInt32

- Candidate id: `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`
- Width: uint32
- Quantity: Raw green-LED photoplethysmography photodiode ADC count from the Samsung Galaxy Watch4 optical heart-rate sensor (column 'PPG GREEN'), sampled about every 40 ms. Unfiltered and unscaled; the CSV prints integral values as e.g. 2217901.0.
- Source: https://physionet.org/content/consumer-grade-wearables/1.0.0/
- Resources: https://physionet.org/files/consumer-grade-wearables/1.0.0/SHA256SUMS.txt, https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/1.0.0/pilot/0/baseline/samsung_bvp.csv, https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/1.0.0/survey_gamification/11/post/baseline/samsung_bvp.csv, https://registry.opendata.aws/consumer-grade-wearables/
- License: Open Data Commons Open Database License v1.0 (ODbL)
- License evidence: https://physionet.org/files/consumer-grade-wearables/1.0.0/LICENSE.txt
- License quote: LICENSE.txt first line: '## ODC Open Database License (ODbL)'. The project page access policy says 'Anyone can access the files, as long as they conform to the terms of the specified license.'
- Natural record: One samsung_bvp.csv: one participant x session x condition recording (pilot: baseline / cognitive_load; survey_gamification: pre|post x baseline / cognitive_load / survey). The sample is the PPG GREEN column in time order.
- Estimated samples: 92
- Estimated primary values: 497,000
- Estimated download bytes: 13,426,952
- Estimated primary bytes: 1,988,000
- Decode path: curl the 92 samsung_bvp.csv paths listed in SHA256SUMS.txt (or the physionet-open S3 mirror) and verify SHA-256. Parse with csv.reader: header 'PPG GREEN,time'. Require each value to be finite, integral (x == int(x)) and within 0 < x < 2^32, then pack '<I' with array('I'). The time column (epoch seconds) can be an auxiliary series or be dropped.
- Novelty kind: new_source
- Measurement type: wearable_ppg_raw_adc_counts
- Instrument line: Samsung Galaxy Watch4 optical heart-rate sensor, green-LED PPG raw photodiode counts via Samsung Privileged Health SDK
- Archive collection: physionet_open
- Novelty evidence: novelty.py on the landing URL gives only same-host matches (26 PhysioNet recipes, none from this project). Terms 'cogwear', 'samsung', 'galaxy watch' and 'ppg green' match nothing in recipes, registry, ledger, downstream or downstream_registry. Existing PPG is the 16-bit BIDMC bedside PLETH (clinical_monitor_waveform, i16) and the 8-bit Fitbit HR. No 32-bit PPG and no raw smartwatch photodiode-count family exists at any width.
- Homogeneity: One device (Galaxy Watch4), one channel (green PPG), one unit (raw ADC count), one ~25 Hz cadence. 25 participants across two study arms, recorded 2022 (survey) and 2025 (pilot) on the same watch model. Empatica BVP (float, different device), Muse band powers and EDA/temp are excluded to keep one regime.
- Risks: (1) Small family, about 2 MB primary, though this is the whole natural population. Files range 8.9-280 KB (median about 5.7k values). The smallest may fall under 1,000 values, but the median clears the floor. (2) Values sit around 2^21 (about 2.0-2.3 million), so the top byte is zero. The third byte is genuinely used and pulsatile swings span thousands of counts, so this is not hollow u16, but a judge may note it. (3) Occasional repeated consecutive values (Bluetooth or logger hold). (4) ODbL is share-alike for databases. The repo has accepted ODbL and ODC-By PhysioNet material before, but rights review should confirm. (5) Strict v2 might pair it with other DC-offset integer biosignals (BioSemi EEG counts). The 25 Hz pulsatile waveform with large AC/DC swings should differ from the near-noise 24-bit EEG/ABR codes.
- Probe evidence: 2026-12-20 range GETs: pilot/0/baseline/samsung_bvp.csv starts 'PPG GREEN,time / 2217901.0,1767084708.834 / 2219241.0,...' (40 ms steps). survey_gamification/11/post/baseline/samsung_bvp.csv starts '2029828.0,1669796618.752 ...'. The S3 listing shows 92 samsung_bvp.csv files totalling 13,426,952 bytes (min 8,938, median 155,778, max 279,811). LICENSE.txt is ODbL. The README confirms 'samsung_bvp.csv - PPG Green signal from Samsung Galaxy Watch4'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_022815_045923.jsonl`).
