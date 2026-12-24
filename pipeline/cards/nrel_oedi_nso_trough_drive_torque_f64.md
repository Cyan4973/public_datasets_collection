# NREL Nevada Solar One (NSO) Wind and Structural Loads on Operational Parabolic Trough Collectors (OEDI submission 5938, CC BY 4.0): drive-shaft torque moment of trough row 1 (Loads_20Hz column R1_DO_Torque), measured by a full strain-gage torque bridge and field-calibrated. 20 Hz, values on an exact 0.001 decimal lattice. One complete UTC-day parquet file per sample. Native Parquet DOUBLE Float64.

- Candidate id: `nrel_oedi_nso_trough_drive_torque_f64`
- Width: float64
- Quantity: Drive torque moment about the trough pivot axis (right-hand positive, field-calibrated full torque bridge on the drive shaft south of the actuator; kN*m per the Sci Data paper), 20 Hz, rounded to 0.001 by the NREL processing
- Source: https://data.openei.org/submissions/5938
- Resources: https://oedi-data-lake.s3.amazonaws.com/?list-type=2&prefix=NSO/loads_20Hz/, https://oedi-data-lake.s3.amazonaws.com/NSO/loads_20Hz/year=2023/month=06/day=11/Loads_20Hz_2023-06-11_00h_to_2023-06-12_00h.parquet, https://github.com/openEDI/documentation/blob/main/NSO.md, https://doi.org/10.1038/s41597-023-02896-4
- License: CC BY 4.0
- License evidence: https://catalog.data.gov/dataset/wind-and-structural-loads-on-parabolic-trough-solar-collectors-at-nevada-solar-one
- License quote: data.gov catalog entry for OEDI submission 5938 (DOI 10.25984/2001061) lists License: https://creativecommons.org/licenses/by/4.0/. The Sci Data descriptor (Egerer et al. 2024) is also 'licensed under a Creative Commons Attribution 4.0 International License'.
- Natural record: One daily Loads_20Hz parquet file (00:00-24:00 UTC, 1,728,001 rows at 20 Hz). The sample is the R1_DO_Torque column of that day, in stored time order, with the few NaN gaps dropped. Use complete days only and skip the partial first and last hour files.
- Estimated samples: 30
- Estimated primary values: 51,800,000
- Estimated download bytes: 90,000,000
- Estimated primary bytes: 415,000,000
- Decode path: S3 supports Range (206 verified). Fetch the parquet footer (last ~1 MB), parse the FileMetaData with the repo's pure-stdlib minipq.py (thrift compact reader plus snappy, in datasets/hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64/scripts/), then range-read only the R1_DO_Torque column chunk (~2.6 MB per day, one row group). Decode the dictionary page and RLE_DICTIONARY data pages (snappy, codec 1) to little-endian float64 and drop NaN. My probe script /tmp/autocollect/scripts/pqprobe.py decoded a full day this way with stdlib only.
- Novelty kind: new_modality
- Measurement type: csp_collector_structural_wind_load
- Instrument line: NREL strain-gage full torque bridge on the parabolic-trough drive shaft (Nevada Solar One, rows 1/2/4), 20 Hz load DAQ
- Archive collection: oedi_data_lake_nso
- Novelty evidence: novelty.py --url on the OEDI NSO prefix shows host-only matches (resstock, inspire agrivoltaic, pvdaq, tts), nothing under NSO/. The terms 'Nevada Solar One', 'parabolic trough' and 'Loads_20Hz' match nothing in recipes, registry, ledger or downstream. No measurement type for CSP collector structural wind loads, torque bridges or drive-shaft torque exists in the vocabulary; the nearest are machining_cutting_force (32), crash_test_transducer (32) and mooring_line_load_tension (64, Azura WEC load cell, different physics and lattice).
- Homogeneity: One sensor type (field-calibrated full torque bridge) on one drive shaft (row 1, drive side), one unit, one 0.001 lattice, one 20 Hz cadence, one processing pipeline (parquet-cpp-arrow 11). Rows R2/R4 have identical torque sensors and could only be added as further samples of the same series, but R1 alone over ~30 days is the clean single-component choice. Do not bundle bending, tilt, displacement, accelerometer or anemometer columns.
- Risks: (1) Strict v2: this is a 0.001-lattice smooth-plus-turbulent f64 signal. A full day has 4,347 distinct values and compresses 5.72x with zlib and 8.13x with xz, so it is far from the generic noisy-f64 cluster, but other decimal-lattice sensor families (e.g., the Qualisys head marker at 0.001 mm, the HVO tiltmeter at 1e-6 V) could sit close. (2) The loads campaign covers only 2022-11-19 to 2023-06-12 (150 daily keys, some partial). (3) Daily 20 Hz samples are big (13.8 MB each), so cap the day count to stay well under 1 GB. (4) Some columns in some files are empty (51-byte chunks, e.g., R4_Disp_Center), so validate that the chosen column is non-degenerate per day. (5) Torque units should be confirmed from the paper's variable table.
- Probe evidence: 1-byte range GET on a 2023-06-11 daily file returned 206. The S3 listing has 150 loads_20Hz keys totalling 23.4 GB. Footer parse: 1,728,001 rows, 1 row group, R1_DO_Torque chunk 2,575,485 bytes (snappy, DOUBLE). I range-decoded the full day: n=1,727,920 non-NaN, 4,347 distinct, min -5.735, max 1.344, about 0.75% float32-exact, zlib 5.72x, xz 8.13x, values like 0.168, 0.184, 0.2, 0.209. A 1-hour file showed the same lattice for Bending, Disp and Tilt.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_64bit/scout.20261223_162956_665349.jsonl`).
