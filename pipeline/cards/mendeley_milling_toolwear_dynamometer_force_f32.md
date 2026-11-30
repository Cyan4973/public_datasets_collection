# Multivariate Milling Tool-Wear Time Series (Mendeley zpxs87bjt8 v3, 9 Cutters x 3 Five-Axis Machining Centers, Cast Iron Shoulder Milling): Dynamometer Process Forces Fx/Fy/Fz at 25 kHz, Native Float32 HDF5

- Candidate id: `mendeley_milling_toolwear_dynamometer_force_f32`
- Width: float32
- Quantity: Three-component cutting (process) force in N measured by a table dynamometer at 25 kHz during 3-axis shoulder milling of cast iron with TiN-TiAlN carbide end mills, run from new to end of life (flank wear VB 14→150 µm).
- Source: https://data.mendeley.com/datasets/zpxs87bjt8/3
- Resources: https://data.mendeley.com/public-api/datasets/zpxs87bjt8, https://data.mendeley.com/public-files/datasets/zpxs87bjt8/files/5ffbd461-9b5a-4569-892b-be0a86f51561/file_downloaded
- License: CC BY 4.0
- License evidence: https://data.mendeley.com/public-api/datasets/zpxs87bjt8
- License quote: Mendeley public API record: name 'Multivariate time series data of milling processes with varying tool wear and machine tools', version 3, data_licence short_name 'CC BY 4.0'.
- Natural record: One milling run file (M<m>T<t>R<r>C<c>VB<vb>.h5): /signals_sensor/force_sensor_x, _y, _z, each [1,110250] float32 (4.41 s at 25 kHz). One sample per run, holding the three force components as one series, or three channel series.
- Estimated samples: 300
- Estimated primary values: 99,000,000
- Estimated download bytes: 475,000,000
- Estimated primary bytes: 397,000,000
- Decode path: HDF5 superblock v0 with new-style compact groups (Link messages 0x06 in v1 object headers). Datasets are chunked, deflate-filtered float32 LE. Decoded with a pure-stdlib walker: parse link messages, then B-tree v1 chunk index, zlib, struct '<f'. The /signals_machine group (500 Hz drive torques) uses dense link storage and is not needed. File list and sha256 come from the public API JSON (6,419 files, per-file download_url, no login). filelist.csv gives labels for a deterministic stratified subset across machines M1-M3, tools and wear levels.
- Novelty kind: new_quantity
- Measurement type: machining_cutting_force
- Instrument line: Table piezoelectric dynamometer (25 kHz) on 5-axis milling centers
- Archive collection: mendeley_data
- Novelty evidence: novelty.py --url data.mendeley.com/datasets/zpxs87bjt8 --terms milling dynamometer 'tool wear' 'cutting force': no matches for this source. The only related family is bosch_cnc_milling_ciss_vibration_i16 (16-bit accelerometer vibration, a different sensor and quantity). There is no cutting or process-force type in the vocabulary (force_plate_signal is human gait GRF). Dynamometer forces are strongly periodic tooth-passing waveforms with a large DC component that drifts with wear, statistically unlike zero-mean accelerometer noise.
- Homogeneity: One quantity (process force in N, 25 kHz), same dynamometer setup, identical workpieces and process parameters on all three machine tools (per the dataset description), same tool model. Use only force_sensor_x/y/z. Exclude time_sensor (auxiliary) and the 500 Hz machine-control signals, which have a different rate and quantity. If machine-to-machine differences worry the judge, restrict to M1 (still thousands of runs).
- Risks: (1) The source is 10.6 GB, so the recipe must pin a bounded subset (about 300 runs) with a deterministic stratification rule from filelist.csv and verify sha256 from the API. (2) Run lengths may vary slightly from 110,250; record actual lengths. (3) Mendeley download URLs carry a download_expiry_time (2126, effectively permanent), but pin the dataset version (v3). (4) The x channel has a large positive DC (up to 526 N) while y/z are near zero-mean. That is the same quantity across axes; still, emit each axis as its own series if the judge prefers.
- Probe evidence: Public API: CC BY 4.0, v3, 6,419 files, 10,621 MB; description confirms 'process forces were recorded with a dynamometer with a sample rate of 25 kHz'. Fetched M1T1R100C570VB55.h5 (1,575,905 B, HTTP 200). Decoded /signals_sensor/force_sensor_{x,y,z}: each 110,250 float32. x -170.99..526.41 (109,373 unique), y -134.28..120.94 (108,915 unique), z -128.53..169.73 (109,058 unique). The stretch around sample 50000 shows smooth tooth-pass oscillation (367.48, 364.61, 361.11, ...).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_062913_212318.jsonl`).
