# BatteryDigitalTwin EV Fleet BMS Telemetry (HF BatteryManagerX/BatteryDigitalTwin, Apache-2.0): Per-Cell Voltages of 102-Cell-Series LFP Traction Packs at 10 s Cadence (GB/T 32960-style frames, 30 vehicles, 2024-2025), Native Millivolt Codes as UInt16, One Vehicle-Day per Sample

- Candidate id: `hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16`
- Width: uint16
- Quantity: Individual series-cell terminal voltage reported by the vehicle BMS, millivolts (GB/T 32960 single-cell voltage is a WORD at 0.001 V/bit). Each snapshot is a 102-value frame of all series-cell positions in pack order; frames follow one another in time order. Observed range about 3130-3645 mV (LFP plateau), with occasional 0 = missing cell reading.
- Source: https://huggingface.co/datasets/BatteryManagerX/BatteryDigitalTwin
- Resources: https://huggingface.co/datasets/BatteryManagerX/BatteryDigitalTwin/resolve/db92286f67df66a7af5ef80684991f09eaf395d1/vehicle11.csv, https://huggingface.co/datasets/BatteryManagerX/BatteryDigitalTwin/resolve/db92286f67df66a7af5ef80684991f09eaf395d1/vehicle40.csv, https://huggingface.co/api/datasets/BatteryManagerX/BatteryDigitalTwin/tree/main
- License: Apache-2.0 (Hugging Face dataset card license field)
- License evidence: https://huggingface.co/datasets/BatteryManagerX/BatteryDigitalTwin/blob/main/README.md
- License quote: --- license: apache-2.0 --- (the whole README front matter; the HF API also reports tag 'license:apache-2.0')
- Natural record: One vehicle-day: every complete calendar day of one vehicle's 10 s BMS frames, flattened frame-major as 102 cell voltages per snapshot. Rows are time-ordered in each vehicleNN.csv (vehicle11 starts 2024-05-08; byte offset 400 MB is 2025-04-30), so a bounded byte-range prefix per vehicle gives complete days. Drop the last partial day.
- Estimated samples: 1,000
- Estimated primary values: 160,000,000
- Estimated download bytes: 1,250,000,000
- Estimated primary bytes: 320,000,000
- Decode path: curl a bounded range (e.g. first ~40 MB) of each of the 30 pinned-revision vehicleNN.csv files (0.70-4.37 GB each, 39.5 GB total). In Python stdlib: split rows on '\n<idx>,YYYY-MM-DD ' (the cell array is a quoted multi-line numpy-style '[3.315 3.316 ...]' string), drop the trailing partial row and day, parse the cell_battery_voltage list with str.split(), and store int(round(v*1000)) as uint16 LE via struct. Check count == cell_battery_total == 102. Group by date(acqtime).
- Novelty kind: new_quantity
- Measurement type: battery_cell_voltage_frame
- Instrument line: EV traction-pack BMS per-cell voltage telemetry (GB/T 32960-style, 102s LFP packs, 10 s frames)
- Archive collection: huggingface/BatteryManagerX
- Novelty evidence: No local recipe, staging draft, registry row or pipeline row references BatteryManagerX/BatteryDigitalTwin or BMS cell voltages (grep of datasets/, staging/, attempts/, pipeline/; novelty.py --url crashes on a malformed repo URL, so I checked by grep). The vocabulary has battery_voltage only as pack/cycler terminal voltage at f64/f32 (kollmeyer, rwth_isea). Nothing battery-related exists at 16 bits locally or downstream (--list-width 16). --type battery_cell_voltage_frame: 0 families.
- Homogeneity: All four probed vehicles report exactly 102 cells per frame with LFP-plateau voltages on the same 1 mV lattice and the same 10 s frame cadence: one fleet, one pack design. Keep one series only (cell voltage frames). Do not bundle current, pack voltage or temperatures. Exclude any vehicle with a different cell count rather than mix pack designs.
- Risks: (1) Provenance and rights: the uploader (created 2026-10-09) gives only an Apache-2.0 tag and an empty README, with no stated origin, so a judge may call the rights unclear. No personal columns (no GPS or VIN). (2) Strict v2: the frames are highly compressible and multi-regime (zlib 3.5x while driving, 36x at rest), which is distinctive, but parked days may be near-constant. (3) Sporadic 0 mV readings: keep them natively and document them as missing. (4) It is a range-prefix download, so the builder must pin prefix sizes and hashes.
- Probe evidence: HF API tree: 30 CSVs, vehicle11-40, 39.5 GB total, sha db92286f. vehicle11.csv x-linked-size is 1032633151. 300 KB range GETs at offset 400 MB on vehicles 11/20/30/39 gave 386-387 rows each, all with 102 cells. mV ranges: 3269-3645 (313 distinct), 3203-3224 (20 distinct), 0-3404, 3130-3333. The u16 stream compresses zlib 3.46/36.3/4.0/4.3 and xz 5.1/55/6.1/6.0. Rows are ~777 bytes each, at a 10 s cadence.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_010635_833286.jsonl`).
