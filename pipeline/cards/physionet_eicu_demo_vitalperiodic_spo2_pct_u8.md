# eICU Collaborative Research Database Demo 2.0.1 (PhysioNet, Open Access, ODbL 1.0; Philips eICU program, multi-centre US ICUs): Bedside-Monitor Pulse-Oximetry Oxygen Saturation SpO2 (vitalPeriodic.sao2, 5-minute median of interfaced monitor values, integer percent) per ICU Unit Stay, Time-Ordered, Native UInt8

- Candidate id: `physionet_eicu_demo_vitalperiodic_spo2_pct_u8`
- Width: uint8
- Quantity: Peripheral oxygen saturation SpO2 (%) from interfaced bedside pulse oximeters, integer percent, 5-min cadence. Observed 0-100, mode 96, heavy 90-100 body with desaturation excursions.
- Source: https://physionet.org/content/eicu-crd-demo/2.0.1/
- Resources: https://physionet.org/files/eicu-crd-demo/2.0.1/vitalPeriodic.csv.gz
- License: ODbL-1.0
- License evidence: https://physionet.org/files/eicu-crd-demo/2.0.1/LICENSE.txt
- License quote: ## ODC Open Database License (ODbL) ... The Open Database License (ODbL) is a license agreement intended to allow users to freely share, modify, and use this Database (project page: 'Open Access'; 'Open Data Commons Open Database License v1.0')
- Natural record: One ICU patient unit stay (patientunitstayid): all its non-blank sao2 values ordered by observationoffset (minutes from unit admission)
- Estimated samples: 400
- Estimated primary values: 1,200,000
- Estimated download bytes: 19,391,070
- Estimated primary bytes: 1,200,000
- Decode path: Single curl of vitalPeriodic.csv.gz (19,391,070 B; pin sha256 from SHA256SUMS.txt). gzip + csv.reader with header vitalperiodicid, patientunitstayid, observationoffset, temperature, sao2, heartrate, .... Rows are NOT grouped or sorted, so collect (observationoffset, sao2) per stay and sort by offset (no duplicate offsets seen in the probe). Drop blank sao2 (~29% of rows) and count them. Values must be decimal integers 0..100 (0 kept as stored). Emit one uint8 file per stay with >=1000 kept values. Stdlib only.
- Novelty kind: new_quantity
- Measurement type: pulse_oximetry_oxygen_saturation
- Instrument line: Interfaced ICU bedside monitors (Philips eICU vitalPeriodic 5-min medians)
- Archive collection: PhysioNet eICU-CRD Demo
- Novelty evidence: novelty.py --url https://physionet.org/content/eicu-crd-demo/2.0.1/ --terms eicu sao2 vitalperiodic: no recipe, registry, ledger or downstream match (host-only overlap with other PhysioNet recipes). --type pulse_oximetry_oxygen_saturation: 0 members. The vocabulary has no SpO2 or oxygen-saturation type at any width. Nearest types: capnometry_end_tidal_co2 (VitalDB ETCO2 u8, 2 s, highly persistent), wearable_heart_rate (Fitbit u8), clinical_monitor_waveform (PPG waveforms at 16 bits). I checked alternative SpO2 sources and rejected each: VitalDB PLETH_SPO2 (almost always 100), MIMIC-III numerics (tenths, u16), UCDDB EDF (non-integer scaling), Apnea-ECG (100x upsampled, 8 records).
- Homogeneity: One table column (sao2), one unit (integer %), one cadence (5-min medians of interfaced monitor data, the eICU vitalPeriodic definition), one program (Philips eICU, 2014-2015 US ICUs). Other vitalPeriodic columns are excluded so the family stays a single quantity.
- Risks: Thin-ish population. Most stays are short (prefix probe: median 265 non-blank values per stay), so only stays with >=1000 values qualify. Estimated ~400 samples and ~1.2 M values (~1.2 MB), above the floors but small; the true count is only known after the full 19 MB download because rows interleave across stays. ODbL is share-alike, though a PhysioNet ODbL dataset (CogWear) is already accepted. Strict v2 could match it to another noisy bounded integer trend, although the 100-capped left-skewed distribution with desaturation runs is distinctive. Demo-only scope is the documented open subset; full eICU needs credentials.
- Probe evidence: HEAD vitalPeriodic.csv.gz returned 200, content-length 19,391,070. A 4 MB range GET of the prefix (206) decoded 343,613 rows over 593 stays. Header confirmed. sao2 is blank in ~29% of rows, all non-blank tokens are integers <=100, 4 zeros, top values 96/97/95/94/98, no duplicate offsets within a stay. 86 of 592 prefix stays already have >=1000 non-blank values (192 k values). Sorted example stay: 99 98 96 95 93 93 92 93 ... 100 100 99 98 (autocorrelated, with desaturation episodes). The project page shows 'Open Access' and ODbL v1.0.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_8bit/scout.20261222_050409_548691.jsonl`).
