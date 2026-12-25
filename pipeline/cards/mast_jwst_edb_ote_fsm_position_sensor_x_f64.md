# JWST Engineering Database (MAST JWST EDB API, NASA mission data, CC0): OTE Fine Steering Mirror Measured Position, X Axis (mnemonic SO_ZFXPOSNS, rad, sqlDataType float = SQL double, fixed 10-decimal text). The values sit on a step lattice of about 3.89e-8 rad with only 4-5 significant digits. Telemetry is held between sensor updates at 64 ms cadence, so about 98.7% of values repeat the previous one, with about 400-1,800 distinct values per day. One UTC day (about 1.35M values) per sample, 20 evenly spaced days 2022-08..2026-12. Decimal text parsed to Float64.

- Candidate id: `mast_jwst_edb_ote_fsm_position_sensor_x_f64`
- Width: float64
- Quantity: Measured angular position (rad) of the JWST Optical Telescope Element fine steering mirror about its X axis, from the FSM position sensors. This is the measured response, not the ACS-commanded angle that the accepted SA_ZADUCMDX family holds.
- Source: https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SO_ZFXPOSNS-20250615T000000-20250615T235959.csv
- Resources: https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SO_ZFXPOSNS-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv
- License: Public domain / CC0 (NASA mission data at MAST; EDB telemetry is not exclusive-access data)
- License evidence: https://archive.stsci.edu/publishing/data-use
- License quote: I used the same rights basis as the accepted EDB recipes (mast_jwst_edb_acs_fsm_adu_command_angle_x_f64 README): 'License: MAST data-use policy. NASA mission data at MAST are public domain (CC0). EDB telemetry is not exclusive-access data...'
- Natural record: One EDB mnemonic over one UTC day (API day-window CSV).
- Estimated samples: 20
- Estimated primary values: 27,000,000
- Estimated download bytes: 1,750,000,000
- Estimated primary bytes: 216,000,000
- Decode path: curl the day-window CSV (about 87 MB, resumable .part, stall-based limits). Validate the header 'theTime,MJD,euvalue,sqldataType' and drop the boundary row before the window. Parse euvalue with float() to array('d') in stored order and write little-endian float64. Pure stdlib, streaming line parse.
- Novelty kind: new_quantity
- Measurement type: fine_steering_mirror_position_sensor
- Instrument line: JWST Optical Telescope Element Fine Steering Mirror position sensors, X axis (EDB mnemonic SO_ZFXPOSNS)
- Archive collection: MAST JWST Engineering Database (EDB) API
- Novelty evidence: There is no ledger, registry or downstream match for SO_ZFXPOSNS. The nearest relative is the accepted ACS command mnemonic SA_ZADUCMDX (measurement_type fine_steering_mirror_pointing_command; 256 ms cadence, about 43% held repeats, 10-decimal arcsec with full jitter). This mnemonic is the OTE subsystem's measured sensor position in rad. Its regime is very different: 64 ms cadence, 98.6-98.7% held repeats (mean run about 70), 394-1,823 distinct per day, minimum step about 3.89e-8 rad, values like 0.0000012840 with 4-5 significant digits, zlib about 93x. --type fine_steering_mirror_position_sensor returns 0 members.
- Homogeneity: One mnemonic, one axis (the Y twin SO_ZFYPOSNS is excluded as a symmetric sibling), one unit and lattice, fixed 64 ms telemetry cadence, science-operations era only (2022-08 onward, matching the accepted FSM-command recipe's window).
- Risks: 98.7% held repeats could be read as telemetry oversampling. The judge accepted held runs in ABP and ADUCMDX, but this is much more extreme. Still, no single value exceeds about 3% of a day, so the fill gate is not hit. The download is heavy: about 87 MB of CSV per day for about 10.8 MB of f64, and 20 days is about 1.75 GB, so the builder should check the driver byte cap and reduce the day count if needed. It shares the physical FSM with an accepted family, so the judge may raise sibling concerns, but the bytes and statistics differ strongly. Commissioning-era days should stay excluded.
- Probe evidence: 2026-12-25. Full day 2025-06-15 fetched (87,119,001 bytes, 1,349,989 rows): 1,823 distinct, top value -1.1284e-06 at 2.8%, repeat-previous 0.986, 0.3% float32-exact, zlib 93.5x, smallest lattice step 3.89e-8. First 15 MB of 2023-03-01: 233,406 rows, 394 distinct, repeat 0.987. The dictionary lists SO_ZFXPOSNS as OTE, float, unit rad, 'x axis position of the FSM'.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_095039_987444.jsonl`).
