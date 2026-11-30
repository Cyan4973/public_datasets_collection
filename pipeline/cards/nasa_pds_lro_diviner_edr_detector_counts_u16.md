# LRO Diviner Lunar Radiometer Experiment Level-1 EDR Raw Thermopile Detector Counts (9 Channels x 21 Detectors per Sounding, Hourly Tables), Native 16-bit ADC Counts as UInt16

- Candidate id: `nasa_pds_lro_diviner_edr_detector_counts_u16`
- Width: uint16
- Quantity: Raw 16-bit ADC counts of the 189 Diviner thermopile detectors (solar and thermal-IR channels A1-A6, B1-B3, 21 detectors each) sampled every sounding (~0.128 s). They include lunar surface views, space views and blackbody calibration views. Observed range 21627..29658, with per-channel offsets and ~140-1900 distinct levels per channel.
- Source: https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/
- Resources: https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001/label/dlre_edr.fmt, https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001/data/2012/201201/20120101/, https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001/data/2012/201201/20120101/2012010100_edr.tab, https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/readme.txt
- License: NASA PDS public archive (NASA SMD open science-information policy); Diviner is a NASA/JPL instrument
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One hourly Diviner EDR table (YYYYMMDDHH_edr.tab, ~74.7 MB ASCII, ~27-28k soundings). Sample = soundings x 189 detector-count columns, row-major (A1_01..B3_21), taken from the last 189 CSV fields. Housekeeping columns are dropped, and Q / MODE are optionally kept as auxiliary.
- Estimated samples: 16
- Estimated primary values: 84,000,000
- Estimated download bytes: 1,200,000,000
- Estimated primary bytes: 168,000,000
- Decode path: Each .tab is a comma-separated ASCII table described by label/dlre_edr.fmt. '#' comment lines carry headers. Parse with csv.reader, keep rows whose Q == '0' and whose last 189 fields are integers, and pack those 189 fields as '<H'. Validate 0..65535 and no -9999 in detector columns (none in the probe). Pure stdlib csv/struct.
- Novelty kind: new_modality
- Measurement type: thermal_ir_radiometer_counts
- Instrument line: lro_diviner_thermopile_array
- Archive collection: nasa_pds_geosciences_lro_diviner
- Novelty evidence: novelty.py --url on the dlre-2-edr path: same host only (other instruments). Terms Diviner/thermopile have no matches. 'radiometer' hits only ESA-CCI soil moisture f32 and a CTF MEG i32 (term noise). --type thermal_ir_radiometer_counts returns 0 members. No multi-channel filter-radiometer raw detector counts exist in the corpus at any width.
- Homogeneity: One instrument, one EDR product type and version, one ADC unit (raw counts, uncalibrated). All 189 detectors of each sounding are kept in fixed column order, and samples are pinned hourly files spread over 2012 (e.g. one or two per month). Calibration space/blackbody looks are part of the native stream, not separate regimes.
- Risks: Download-heavy: ~7.5x ASCII overhead, so 16 hourly files is ~1.2 GB. The sample count is modest (16-20) because each hour is a large natural record. The signal is a high offset with low variance (~1000 counts per channel), the same shape as u16 ADC streams already rejected by zlsim (VitalDB AWP was close to FLIR thermal). The interleaved 189-detector row structure with 9 channel offsets may still separate it. Lower confidence than the CIRS and SHERLOC cards.
- Probe evidence: Listed lrodlr_0001/data/2012/201201/20120101: hourly *_edr.tab of 74,718,592 bytes plus .lbl/.xml. Fetched label/dlre_edr.fmt (Q, DATE, UTC, SCLK, housekeeping..., A1_01..B3_21). Range-fetched the first 400 KB of 2012010100_edr.tab: 146 data rows of 283 CSV fields, last 189 fields all integers in 21627..29658, no -9999. Per-channel ranges: A1 22361-26785, A2 21627-22595, ..., B3 27442-27592.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_084321_404694.jsonl`).
