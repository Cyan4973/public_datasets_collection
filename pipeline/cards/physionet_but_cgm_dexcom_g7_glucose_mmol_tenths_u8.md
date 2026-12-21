# BUT CGM (Brno University of Technology Continuous Glycaemia, ECG, Activity and Food Intake Database, PhysioNet 1.0.0, CC BY 4.0): Free-Living Dexcom G7 Interstitial Glucose Readings at 5-min Cadence, Device-Reported 0.1 mmol/L Lattice Stored as Integer Tenths (22-222), One Participant Measurement Period (~10 days) per Sample (all 65 periods), UInt8

- Candidate id: `physionet_but_cgm_dexcom_g7_glucose_mmol_tenths_u8`
- Width: uint8
- Quantity: Interstitial glucose concentration from a Dexcom G7 continuous glucose monitor (upper arm), as reported to 0.1 mmol/L and emitted as integer tenths of a mmol/L. The G7 reporting range of 2.2-22.2 mmol/L maps to codes 22-222, so it always fits u8. Observed range 2.2-11.9 mmol/L in healthy, physically active adults.
- Source: https://physionet.org/content/but-cgm/1.0.0/
- Resources: https://physionet.org/files/but-cgm/1.0.0/, https://physionet.org/files/but-cgm/1.0.0/101001/101001_CGM.csv, https://physionet.org/files/but-cgm/1.0.0/LICENSE.txt
- License: CC BY 4.0
- License evidence: https://physionet.org/content/but-cgm/1.0.0/
- License quote: License: Creative Commons Attribution 4.0 International Public License (https://creativecommons.org/licenses/by/4.0/legalcode). 'Anyone can access the files, as long as they conform to the terms of the specified license.'
- Natural record: One participant measurement folder (about 10 consecutive free-living days). Its <id>_CGM.csv holds one Dexcom G7 reading every 5 minutes. Participants 154 and 155 were measured 4 and 3 separate times; each period is its own folder and its own sample.
- Estimated samples: 65
- Estimated primary values: 185,000
- Estimated download bytes: 4,900,000
- Estimated primary bytes: 185,000
- Decode path: curl each https://physionet.org/files/but-cgm/1.0.0/<folder>/<folder>_CGM.csv. The folder list comes from the directory listing (65 numeric folders); each file is about 75 KB. Parse it as UTF-8-SIG text with header 'Timestamp;Glycemia' and ';' separators, and check that every value has exactly one decimal. code = round(value*10); reject outside 22..222. Write the u8 values in timestamp order with no gap filling (sensor warm-up gaps simply shorten the stream). An optional auxiliary series could hold the timestamps.
- Novelty kind: new_modality
- Measurement type: continuous_glucose_monitoring
- Instrument line: dexcom_g7_cgm_upper_arm_5min_mmol_l_tenths
- Archive collection: physionet:but-cgm
- Novelty evidence: novelty.py --terms glucose glycemia: no matches in recipes, registry, ledger, downstream or downstream_registry. No continuous-glucose measurement_type in --vocabulary (the closest wearable types are wearable_heart_rate, electrodermal_activity and wearable_ppg_raw_adc_counts). The BUT CGM source does not appear in datasets/, attempts/dataset_status.tsv or pipeline/candidates.tsv. Other CGM sources were checked and rejected: CGMacros is CC BY-NC-SA and its glucose is interpolated; BIG IDEAs Dexcom values are mg/dL and can exceed 255.
- Homogeneity: A single device model (Dexcom G7), a single body site, one unit and lattice (0.1 mmol/L), one 5-min cadence, one cohort and protocol (healthy sporting adults in free living). Every sample is one participant's measurement period, the natural record. No other sensors or units are mixed in; the dataset's ECG, ACC and HR files are excluded.
- Risks: (1) Thin absolute volume: about 185 KB primary, clearing both floors (more than 10,000 values and 100 KB; median about 2,900 values per sample). This is the whole population, not a truncation. (2) Representation: the file stores one-decimal mmol/L text and the u8 code is the decimal fixed-point x10. The judge may compare it to the Kp x3 remap screen-out, though here the 0.1 mmol/L lattice is the device-reported resolution. Declare it derived_operational_numeric. (3) Strict v2: a slowly varying bounded integer series could collide with smooth u8 families (fof2 0.1 MHz, XVPCA ozone, ETCO2, USCRN RH). Probe stats differ from VitalDB ETCO2 (H0 5.1-5.4, delta entropy 3.7-3.9 bits, zero-delta share 0.20, xz 0.61-0.64, against ETCO2 H0 3.2-4.2, delta entropy 0.5-0.8, xz 0.13-0.17), but this was not gate-tested. (4) Dates are shifted into 2100-2199 by design.
- Probe evidence: The page https://physionet.org/content/but-cgm/1.0.0/ states the CC BY 4.0 license, 60 participants, about 10 days each, and 'Every 5th minute, the interstitial glucose value was recorded using a Dexcom G7 CGM sensor'. The directory listing has 65 numeric folders. Fetched 101001_CGM.csv (75,423 bytes): header 'Timestamp;Glycemia', 3,016 rows, values such as 3.7, 3.8, 4.1. Four probed periods (101001, 120001, 140001, 154001) had 2,361-3,016 readings each, all exactly one decimal, no non-numeric values, range 2.2-11.9 mmol/L, H0 5.05-5.43 bits, delta entropy 3.67-3.86 bits, xz 0.61-0.64.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_230047_133507.jsonl`).
