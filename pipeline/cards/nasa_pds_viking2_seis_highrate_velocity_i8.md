# Viking Lander 2 Seismometer (Mars, 1976-1978) High-Rate Mode Raw Velocity Readings: Native 7-bit Signed Digital Units at 20.2 samples/s, X Axis, One Contiguous High-Rate Acquisition Session per Sample (PDS VL2-M-SEIS-5-RDR-V1.0 vpds_high_xdat), Int8

- Candidate id: `nasa_pds_viking2_seis_highrate_velocity_i8`
- Width: int8
- Quantity: Raw ground-velocity readings of the Viking Lander 2 three-axis short-period seismometer in high-rate mode, as 7-bit signed digital units (1 DU ~ 2 nm at 3 Hz) streamed at 20.2 Hz. The archive is wind- and lander-noise dominated, with real seismometer dynamics. About 0.15% of archived values fall outside +/-64 (telemetry glitches) but still fit int8.
- Source: https://pds-geosciences.wustl.edu/missions/vlander/seismic.html
- Resources: https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/data/vpds_high_xdat.csv, https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/data/vpds_high_xdat.lbl, https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/document/vpds_high_xyzdat_format.txt, https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/data/high_wind_summary.tab
- License: NASA PDS public data (NASA SMD open scientific data policy); LicenseRef-NASA-PDS. Same basis as the accepted nasa_pds_viking2_seis_event_envelope_u8 from the same PDS bundle.
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One contiguous high-rate acquisition session: consecutive 83-sample (~4.1 s) rows whose SEISMIC_SOL timestamps are continuous (gap <= ~0.001 sol). X-axis readings concatenated in time order. Probe median ~3,150 values per session, max ~120k.
- Estimated samples: 230
- Estimated primary values: 3,930,000
- Estimated download bytes: 10,339,072
- Estimated primary bytes: 3,930,000
- Decode path: Pure stdlib. CSV with 7 comma-separated fields per PDS3 SPREADSHEET label: record number, decimal sol, acquisition sol, hour, minute, second, then 83 ASCII integers (X_AXIS_READINGS). Parse ints, check range -128..127, and split sessions on SEISMIC_SOL gaps. Emit int8. Use the X axis only; Y and Z are symmetric siblings.
- Novelty kind: new_quantity
- Measurement type: planetary_seismometer_waveform
- Instrument line: Viking Lander 2 three-axis short-period seismometer (high-rate 20.2 Hz mode)
- Archive collection: nasa_pds_geosciences
- Novelty evidence: The accepted nasa_pds_viking2_seis_event_envelope_u8 uses only the vpds_event_{x,y,z}amp.csv files: on-board envelope codes, unsigned 7-bit, event mode. Its manifest resources do not include the vpds_high_*dat.csv files. This candidate is a different product and quantity: raw signed velocity waveform at 20.2 Hz in high-rate mode. No 'highrate'/'vpds_high' match in the registry or ledger. Proposed measurement_type planetary_seismometer_waveform: novelty.py --type found 0 members.
- Homogeneity: One instrument (VL2 seismometer), one mode (high rate, 20.2 Hz), one axis (X), one unit (7-bit signed DU). Sessions span Viking 2 sols 0 to ~1500 under the same acquisition process.
- Risks: (1) Same PDS bundle as an accepted family; a judge may call it same-source. The defence is a different product file and quantity (raw waveform vs on-board envelope). (2) Small total volume (~3.9 MB for the whole population). (3) Each 83-sample row shows a recurring record-synchronous lander/telemetry pulse near samples 18-30, giving strongly repetitive structure (xz 0.22). That is good for compression distinctness but may read as an instrument artifact. (4) Some sessions are single 83-value rows; the median stays above 1,000. Do not merge sessions to pad. (5) Strict v2 could still match a low-amplitude int8 waveform family.
- Probe evidence: One-byte range GET on vpds_high_xdat.csv returned 206; the listing gives size 10,339,072 and the label gives ROWS 47,361 x 83 items. Range-fetched the first 1.5 MB (6,949 rows, 576,767 values): min -128, max 127, 248 distinct values, 99.85% within [-64, 63], H0 3.79 bits, zlib 0.257, xz 0.218. Most common values: 0, 1, 2, 3, -1, 4. 35 sessions in the slice; median 3,154 values, max 119,769. The format doc states '7 bit signed integers ... acquired at 20.2 samples per second per channel'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_014547_277392.jsonl`).
