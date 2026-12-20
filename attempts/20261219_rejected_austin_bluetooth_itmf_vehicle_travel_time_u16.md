# austin_bluetooth_itmf_vehicle_travel_time_u16

- Date: 2026-12-19
- Status: rejected
- Candidate dataset: City of Austin Bluetooth Travel Sensors - Individual Traffic Match Files (ITMF, Public Domain): Per-Vehicle Travel Times Between Consecutive Bluetooth Readers (integer seconds), One Origin-Destination Road Segment x Month per Sample, Jan/Apr/Jul/Oct 2016-2017, UInt16
- Source: https://data.austintexas.gov/Transportation-and-Mobility/Bluetooth-Travel-Sensors-Individual-Traffic-Match-/x44q-icha
- Why it looked promising: see `pipeline/cards/austin_bluetooth_itmf_vehicle_travel_time_u16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: itmf_travel_time_seconds_u16 ~ local:nasa_heasarc_nicer_pi_i16:nicer_xray_pi_channel_i16 (fdist 0.0971, d_bf 0.0371, c_top3 0.0371, gap -1.78% vs -1.93%)
- Evidence:
  - 2026-12-19T17:27:21 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261219_170319_475163.jsonl"}
  - 2026-12-19T17:29:54 screened: {"decision": "approve", "reason": "New quantity: per-vehicle road travel times, with no local or downstream equivalent (the only travel_time hit is EM304 acoustic f32). Public Domain is verified in the /api/views/x44q-icha.json metadata. The SoQL CSV endpoint is live and fast: the 2017-01 group quer
  - 2026-12-19T17:44:47 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/austin_bluetooth_itmf_vehicle_travel_time_u16/builder.20261219_172955_484226.jsonl", "cost": 1.9734845999999997}
  - 2026-12-19T18:55:01 download: {"rc": 0, "reason": "", "bytes": 264032974, "log": ".data/pipeline/logs/austin_bluetooth_itmf_vehicle_travel_time_u16/download.20261219_174527.log"}
  - 2026-12-19T22:35:55 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/austin_bluetooth_itmf_vehicle_travel_time_u16/builder.20261219_223419_373239.jsonl", "cost": 0.2707376}
  - 2026-12-19T22:36:27 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/austin_bluetooth_itmf_vehicle_travel_time_u16/`, `.data/logs/austin_bluetooth_itmf_vehicle_travel_time_u16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
