# JWST Engineering Database (MAST JWST EDB API, NASA mission data, CC0): TCS Heater-Control-Loop (HTCL) Instrument-Panel Thermistor Temperatures (mnemonics ST_ZTC{1,2,3}{FGSI,MIRI,NRCD,NRSP}A, A-side only; K, sqlDataType float = SQL double, fixed 10-decimal text). Each value sits on a nonlinear thermistor-calibration dictionary with steps of about 0.0233 K that drift slowly with temperature. Heater-cycled panels sawtooth over about 30-40 levels per day; passive panels sit on 3-5 levels. Cadence 32.8 s (about 2,640 values per day). One mnemonic x UTC day per sample. Decimal text parsed to Float64.

- Candidate id: `mast_jwst_edb_tcs_htcl_panel_thermistor_temperature_f64`
- Width: float64
- Quantity: Spacecraft thermal-control panel temperature (K) of the ISIM instrument panels (FGS/IRSU, MIRI/DITCE, NIRCam, NIRSpec), as read by the TCS heater-control-loop thermistors and calibrated onboard or on the ground through a nonlinear thermistor curve.
- Source: https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/ST_ZTC1MIRIA-20250615T000000-20250615T235959.csv
- Resources: https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/<MNEMONIC>-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv, https://mast.stsci.edu/api/v0/invoke (service Mast.JwstEdb.Mnemonics, the dictionary used to pin the 10 ST_ZTC*A mnemonics)
- License: Public domain / CC0 (NASA mission data at MAST; EDB telemetry is not exclusive-access data)
- License evidence: https://archive.stsci.edu/publishing/data-use
- License quote: I used the same rights basis as the three accepted EDB recipes (mast_jwst_edb_eps_bus_voltage_avg_f64 README): 'License: MAST data-use policy. NASA mission data at MAST are public domain (CC0). EDB telemetry is not exclusive-access data, an HLSP, DSS or GSC.'
- Natural record: One EDB mnemonic over one UTC day (the API's day-window CSV, the same natural record as the three accepted EDB families).
- Estimated samples: 1,590
- Estimated primary values: 4,200,000
- Estimated download bytes: 280,000,000
- Estimated primary bytes: 33,600,000
- Decode path: curl each day-window CSV. The header must be exactly 'theTime,MJD,euvalue,sqldataType'. Drop the boundary row before the window start, keep sqldataType=='float' rows, parse euvalue with float() into array('d') in stored order, and write little-endian float64. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: spacecraft_thermal_control_thermistor_temperature
- Instrument line: JWST Thermal Control Subsystem heater-control-loop (HTCL) panel thermistors on the ISIM instrument panels (EDB mnemonics ST_ZTC1/2/3 x FGSI/MIRI/NRCD/NRSP, A side)
- Archive collection: MAST JWST Engineering Database (EDB) API
- Novelty evidence: novelty.py --terms ST_ZTC1MIRIA SO_ZFXPOSNS HTCL found no recipe, registry, ledger or downstream match. URL matches are same-API only: the three accepted EDB recipes are bus voltage (a linear 1/3-ADC-step lattice dithering over about 4 codes), the FSM command and the attitude quaternion. --type spacecraft_thermal_control_thermistor_temperature returns 0 members, and the vocabulary has no spacecraft thermal-housekeeping type. The regime differs from the accepted EDB families: a nonlinear (Steinhart-type) calibration lattice with non-constant step 0.023301, 0.023306, 0.023311, ... K, heater-cycle sawtooth, about 1-10% repeats.
- Homogeneity: One quantity: panel temperature in K from the same TCS HTCL thermistor type and calibration family, same 32.8 s telemetry cadence. A-side sensors only; the redundant B-side twins (ST_ZTC*B) are excluded as symmetric siblings. The panels differ only in setpoint and level count, like the electrodes of the accepted multi-electrode EEG families. Verified across years: the MIRI A panel showed the same 38-level dictionary on 2022-02-01, 2023-03-01 and 2025-06-15.
- Risks: Low per-sample entropy. Days are statistically similar (a near-duplicate-series concern), and passive panels (e.g. ST_ZTC2NRSPA with 3 levels/day, ST_ZTC1NRCDA with 5) may trip the >=80% single-value fill warning. The builder should exclude any mnemonic-day whose top value reaches 80%, and may drop always-passive mnemonics. The samples are small (about 2.6k values, above the 1,000 median floor). Total output is modest (~34 MB). A fourth EDB family could get extra scrutiny for source concentration.
- Probe evidence: 2026-12-25 probes. The MAST JWST EDB Download/file endpoint returned HTTP 200 for ST_ZTC1MIRIA on 2025-06-15 (174,113 bytes, 2,638 rows), 2023-03-01 (2,638 rows) and 2022-02-01 (2,908 rows), and also for 2024-03-01 (200 on a range GET). Stats for 2025-06-15 MIRI A: 38 distinct, range 280.262-281.128 K, repeat-previous 1.1%, 0% float32-exact, zlib 9.4x. MIRI B: 29 levels. NIRCam TC1 A: 5 levels. NIRSpec TC2 A: 3 levels. The Mast.JwstEdb.Mnemonics dictionary (14,690 mnemonics) lists these with sqlDataType 'float'.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_095039_987444.jsonl`).
