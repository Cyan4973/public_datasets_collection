# UAV-SEAD (Kabaoglu & Sariel) PX4 Multirotor Flight Logs: Attitude-Controller Actuator Commands (actuator_controls_0 roll/pitch/yaw torque + thrust, normalized), Native Float32 ULog

- Candidate id: `hf_uavsead_px4_actuator_controls_f32`
- Width: float32
- Quantity: Normalized flight-controller actuator commands from the PX4 rate controller: control[0..3] = roll, pitch and yaw torque demand (about -1..1) and collective thrust (0..1). Logged at about 250 Hz in each ULog 'D' message of topic actuator_controls_0, field 'float[8] control'. Indices 4-7 are constant (0 / -1) and are dropped.
- Source: https://huggingface.co/datasets/jzx5496/uav-flight-anomaly-dataset
- Resources: https://huggingface.co/api/datasets/jzx5496/uav-flight-anomaly-dataset/tree/main/ulg_files?recursive=true, https://huggingface.co/datasets/jzx5496/uav-flight-anomaly-dataset/resolve/main/ulg_files/00_14_08.ulg, https://huggingface.co/datasets/jzx5496/uav-flight-anomaly-dataset/resolve/main/mapping.json
- License: CC BY 4.0
- License evidence: https://huggingface.co/datasets/jzx5496/uav-flight-anomaly-dataset/resolve/main/README.md
- License quote: license: cc-by-4.0 ... Curated by: Aykut Kabaoglu - License: Creative Commons Attribution 4.0 International (CC BY 4.0) ... Data was harvested from a fleet of custom-built, PX4-based UAVs.
- Natural record: One flight log (.ulg file). The sample is that flight's actuator_controls_0 control[0..3] series, stored as planar channels or interleaved per record.
- Estimated samples: 220
- Estimated primary values: 11,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 44,000,000
- Decode path: Pure-stdlib ULog parser, about 40 lines, validated on a real file. Check magic b'ULog\x01\x12\x35' and skip the 16-byte header. Read messages as <HB size,type>. 'F' gives a format string ('actuator_controls_0' = 'uint64_t timestamp;uint64_t timestamp_sample;float[8] control;'). 'A' maps msg_id to topic name. 'D' gives msg_id followed by the payload, and the four controls are struct '<4f' at payload offset 16. Parse the offset from the 'F' definition rather than hard-coding it, because older PX4 versions omit timestamp_sample. File discovery uses the HF tree API with pagination via Link rel=next; 4,237 files, 29.9 GB in total, median 4.5 MB. Choose flights by a deterministic size/name rule up to the byte cap.
- Novelty kind: new_modality
- Measurement type: flight_controller_actuator_command
- Instrument line: PX4 autopilot (Pixhawk-class FMU) multirotor rate controller, ULog logger
- Archive collection: huggingface_datasets
- Novelty evidence: novelty.py --url and --terms (ulog px4 actuator multirotor): no recipe, registry, ledger or downstream matches; only the HF host is shared. Nothing in the vocabulary covers closed-loop control commands (vehicle_telemetry holds CAN/OBD speeds and RPM in u8/u16; inertial_vibration holds sensor waveforms). This is a controller output: a PID/feed-forward command with saturation, a thrust plateau and high-frequency torque jitter. That is a different data-generating process from any measured sensor family.
- Homogeneity: One quantity (normalized actuator demand, dimensionless), one autopilot stack (PX4), one curator's fleet of custom multirotors. Airframes vary, but the units and normalization are fixed by PX4's mixer interface. Keep only control[0..3]. Do not mix in actuator_outputs (PWM µs), which is a different quantity and lattice. The thrust channel is smoother and has repeated values (about 1.7k unique per 13k records), while the torque channels are nearly all unique. If the judge objects, emit the thrust channel as its own series.
- Risks: (1) The HF repo holds 4,237 .ulg files but the card counts 3,196 raw flights; some files may be 0 bytes or tiny (min size 0), so skip files below ~200 KB or without actuator_controls_0. (2) The extraction ratio is low (~14% of ULog bytes are this topic and half of that is timestamps/padding), so about 45 MB primary per 1 GB download. That is acceptable but not large; the downloader should prefer larger logs. (3) Very old PX4 logs may name the topic actuator_controls or use a different field layout; parse 'F' definitions dynamically. (4) The CC BY 4.0 grant is on the HF dataset card, and the card states the logs come from the curator's own fleet.
- Probe evidence: HF API: license cc-by-4.0, gated=False. The paginated tree listed 4,237 .ulg files totalling 29.89 GB (quartiles 1.2/4.5/10.3 MB, max 101 MB). Fetched ulg_files/00_14_08.ulg (4,715,969 B, HTTP 206 via range GET). It parsed cleanly: actuator_controls_0 has 13,104 records, format 'uint64_t timestamp;uint64_t timestamp_sample;float[8] control;'. control[0] range -1.166..0.571 with 13,102 unique values, control[1] -0.444..0.453, control[2] -0.080..0.051, control[3] 0..0.843 (1,765 unique), control[4]=0, control[7]=-1. Other topics present include sensor_combined (float32 gyro/accel), actuator_outputs (float PWM, integer-valued) and vehicle_attitude.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_062913_212318.jsonl`).
