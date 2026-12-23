# PhysioNet Pulse Transit Time PPG Dataset v1.1.0 (Mehrgardt et al., ODbL 1.0): Finger PPG-Sensor Attachment Pressure from a TAL221 Miniature Load Cell Read by an HX711 24-Bit Load-Cell ADC (channel lc_1; 80 Hz conversions sample-held on the rig's 500 Hz grid), Raw Signed ADC Counts as Published in the csv/ Release, One Subject-Activity Record (sit/walk/run) per Sample, Int32

- Candidate id: `physionet_ptt_ppg_hx711_finger_loadcell_counts_i32`
- Width: int32
- Quantity: Raw HX711 24-bit two's-complement ADC count of load cell 1 (TAL221, 100 g), measuring the mechanical attachment pressure of PPG sensor 1 on the finger during sitting, walking and running. Absolute counts around 6.2-6.7 million (tare offset plus force signal), with sample-and-hold runs of about 6 rows per 80 Hz conversion and median non-zero step of about 700 counts in the probe
- Source: https://physionet.org/content/pulse-transit-time-ppg/1.1.0/
- Resources: https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/1.1.0/csv/, https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/1.1.0/SHA256SUMS.txt, https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/1.1.0/RECORDS, https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/1.1.0/README.txt
- License: ODbL-1.0 (Open Data Commons Open Database License v1.0)
- License evidence: https://physionet.org/content/pulse-transit-time-ppg/1.1.0/
- License quote: License: Open Data Commons Open Database License v1.0 (project page); LICENSE.txt: '## ODC Open Database License (ODbL)'. 21 accepted local recipes already use ODbL.
- Natural record: One complete subject-activity recording (s<N>_<sit|walk|run>.csv, about 8 min at 500 Hz, about 240k rows); the lc_1 column in stored row order
- Estimated samples: 66
- Estimated primary values: 16,000,000
- Estimated download bytes: 2,664,000,000
- Estimated primary bytes: 64,000,000
- Decode path: curl each csv/<record>.csv (S3 physionet-open, SHA256SUMS.txt pins all 67 CSVs). Python csv module: header 'time,ecg,peaks,pleth_1..pleth_6,lc_1,lc_2,temp_1..3,a_x..g_z'. Take column lc_1 as int (it is already an integer in the CSV), check it is within the signed 24-bit range, and pack as '<i4'. Do not emit the time column, the header demographics, or other channels.
- Novelty kind: new_quantity
- Measurement type: ppg_sensor_attachment_force_load_cell_counts
- Instrument line: TAL221 100 g miniature load cell + Avia HX711 24-bit ADC on a custom ARM Cortex-M4 multi-site PPG rig (MAX30101/MPU-9250/AD8232)
- Archive collection: physionet.org
- Novelty evidence: novelty.py --terms 'hx711', 'attachment pressure' and 'contact force' give no matches in recipes, registry, ledger or downstream. 'load cell' matches only nhtsa_vehdb_ncap_barrier_loadcell_force_f32 (crash-barrier force in newtons at 10 kHz, a different quantity and regime). No recipe or ledger entry references pulse-transit-time-ppg (grep of datasets/, attempts/, pipeline/). The WFDB .dat release requantizes everything to 12-bit format 212; only the csv/ release keeps the native 24-bit counts. measurement_type has 0 members.
- Homogeneity: One channel (lc_1, load cell on PPG sensor 1) from one custom rig: identical HX711 at 80 Hz, same 500 Hz logging grid, 22 subjects x 3 activities. lc_2 is a symmetric sibling (sensor 2) and is deliberately excluded. All values are raw counts in the same units and offset regime.
- Risks: (1) Extraction ratio: about 2.66 GB of CSV for about 64 MB kept. The kept signal is not thin, and no leaner source exists, because the WFDB copy is requantized to 12 bits. (2) The repeat runs come from the published 500 Hz logging of an 80 Hz ADC. They are kept as published, not deduplicated. A judge may ask whether to keep them; they are the native logged stream. (3) Strict v2: the 24-bit physiological ABR (EARH) was a clone of 24-bit PCM. Here the large constant offset and the held runs should separate it, but this is unmeasured. (4) Check that all 66-67 records carry lc_1 (some records may have a disconnected load cell, i.e. constant values); verify.sh should reject degenerate constant series.
- Probe evidence: S3 one-byte range GET -> 206. A 400 KB range of csv/s10_run.csv: 2,416 rows; lc_1 min 6,259,300, max 6,299,533, 414 distinct, mean run 5.79 rows (about 500/80), median |step| 704; lc_2 6.37-6.63 M. Header s10_run.hea: 18 channels, 500 Hz, 242,815 samples, WFDB format 212. README: '2x TAL221100g miniature load cells (lc_1, lc_2) measuring the mechanical attachment pressure, connected to 2x HX711 24-bit loadcell amplifier measuring at 80Hz'. S3 listing: 67 CSV keys totalling 2.664 GB (about 40 MB each).

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_32bit/scout.20261222_210100_803817.jsonl`).
