# Princeton MagNet Power-Magnetics Ferrite Core Measurements: Filtered Single-Cycle Excitation Voltage and Current Waveforms (Cycle.mat, materials 3E6 and N30), Native Float64

- Candidate id: `princeton_magnet_ferrite_single_cycle_vi_f64`
- Width: float64
- Quantity: Per-measurement single-cycle winding voltage (V) and excitation current (A) waveforms, 1024 points per cycle, measured on ferrite toroid cores under sinusoidal / triangular / trapezoidal excitation with DC bias and temperature control (Princeton Power Electronics Lab MagNet test bench), aligned and filtered into one cycle by the Princeton pipeline; stored as MATLAB double.
- Source: https://huggingface.co/datasets/minjiechen/MagNet
- Resources: https://huggingface.co/datasets/minjiechen/MagNet/resolve/main/releases/magnet-steady-state-raw/data/cycle/3E6/3E6_TX-22-14-6.4_Data1_Cycle.mat, https://huggingface.co/datasets/minjiechen/MagNet/resolve/main/releases/magnet-steady-state-raw/data/cycle/N30/N30_22.1X13.7X6.35_Data1_Cycle.mat, https://huggingface.co/datasets/minjiechen/MagNet/resolve/main/releases/magnet-steady-state-raw/source-catalog.json, https://huggingface.co/datasets/minjiechen/MagNet/resolve/main/releases/magnet-steady-state-raw/LICENSE
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/minjiechen/MagNet/resolve/main/releases/magnet-steady-state-raw/LICENSE
- License quote: This MagNet dataset release is licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0).
- Natural record: One measurement = one single-cycle record: column j of /Data/Voltage and /Data/Current (HDF5 dims (1024, N), i.e. MATLAB N x 1024), 1024 float64 values each. 3E6 file: N = 7013 measurements; N30 (154 MB) ~14k. Two series (voltage, current), ~21k samples each, 1024 values per sample.
- Estimated samples: 42,000
- Estimated primary values: 43,000,000
- Estimated download bytes: 230,373,072
- Estimated primary bytes: 345,000,000
- Decode path: curl the two Cycle.mat files (HF resolve URLs, range-capable, revision b07e355860adaa8ed7ac91c39a5179817836e9e9 to pin). MATLAB v7.3 = 512-byte userblock + HDF5 superblock v0, old-style groups. /Data/Voltage and /Data/Current: float64 (class 1, size 8), chunked (chunk 1024 x 7), deflate filter only -> parse chunk B-tree (type 1) and zlib.decompress each chunk (stdlib), then de-interleave chunk [1024][7] into 7 measurement columns. Verified end-to-end with a pure-stdlib parser in /tmp on the 3E6 file (first Voltage chunk 33,998 B -> 7168 doubles).
- Novelty kind: new_modality
- Measurement type: magnetic_core_excitation_waveform
- Instrument line: princeton_magnet_ferrite_test_bench
- Archive collection: huggingface.co/datasets/minjiechen/MagNet
- Novelty evidence: novelty.py --url https://huggingface.co/datasets/minjiechen/MagNet: same host only (generic HF recipes), no MagNet/minjiechen match; terms MagNet/'core loss'/ferrite/hysteresis: only unrelated 'magnet' substrings (geomagnetic, MEG, spacecraft magnetometers). --type magnetic_core_excitation_waveform --archive huggingface.co/datasets/minjiechen/MagNet: 0/0. No power-magnetics / material B-H characterization family in vocabulary at any width (closest grid_point_on_wave i16, battery_voltage).
- Homogeneity: One test bench and processing pipeline, one record shape (1024-point single cycle), fixed units (V, A). Keep voltage and current as separate series; keep to a fixed material set (3E6, N30; optionally T37 +248 MB). Excitation shapes (sine/triangle/trapezoid) are all part of the same documented measurement protocol; do not mix the training-ready float32 B/H parquet or the Combined raw scope files.
- Risks: Breadth: sinusoidal cycles are smooth periodic curves that zlsim could match to an existing smooth f64 family (HRIR, battery voltage); triangular/trapezoidal (piecewise-constant V, piecewise-linear I) should differ. Values are pipeline-filtered derivatives, not instrument-native (README says so explicitly). The HF release is a 2026 repackaging of the Princeton MagNet data (owner-approved per source-catalog); T37 carries a documented provenance exception, so avoid T37 if the judge objects. Many small 8 KB samples (~42k).
- Probe evidence: HF API: license cc-by-4.0, 15 Combined + 15 Cycle .mat files; Cycle 3E6 76,127,234 B, N30 154,245,838 B (range GET -> 206 for both). Range-read and parsed 3E6 HDF5 with a stdlib parser: Voltage/Current shape (1024, 7013) float64, deflate, chunk (1024,7); first chunk decoded: values like 1.2765252354090282, -1.26261537647795; 7168/7168 distinct, 0/7168 float32-representable, no low-mantissa-zero pattern -> genuine full-precision float64, not a widened ADC lattice (unlike the screened-out ISIS BPM case). Training-ready parquet B/H are float32, hence the raw Cycle files are the 64-bit source.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_64bit/scout.20261129_233610_137882.jsonl`).
