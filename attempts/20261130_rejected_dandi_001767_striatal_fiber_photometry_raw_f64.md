# dandi_001767_striatal_fiber_photometry_raw_f64

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: DANDI:001767 Chantranupong/Sabatini Striatal Multi-Fiber Photometry (ACh / DA / GCaMP sensors, freely moving 2-armed bandit): Raw Non-Z-Scored Photometry Signals (acquisition/raw_photometry_*), Native Float64
- Source: https://dandiarchive.org/dandiset/001767/0.260318.1448
- Why it looked promising: see `pipeline/cards/dandi_001767_striatal_fiber_photometry_raw_f64.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: grab_ach3_raw_photometry_f64 ~ local:leap_climsim_lowres_e3sm_mmf_state_fields_f64:climsim_e3sm_mmf_state_t_f64 (distance 0.0483, loss +0.013); dlight11_raw_photometry_f64 ~ local:leap_climsim_lowres_e3sm_mmf_state_fields_f64:climsim_e3sm_mmf_state_t_f64 (distance 0.0311, loss +0.011); rdah_raw_photometry_f64 ~ local:leap_climsim_lowres_e3sm_mmf_state_fields_f64:climsim_e3sm_mmf_state_t_f64 (distance 0.0383, loss +0.008); mcherry_control_raw_photometry_f64 ~ local:leap_climsim_lowres_e3sm_mmf_state_fields_f64:climsim_e3sm_mmf_state_t_f64 (distance 0.0279, loss +0.011)
- Evidence:
  - 2026-11-30T13:17:03 proposed: {"log": ".data/pipeline/logs/scout_64bit/scout.20261130_125848_627517.jsonl"}
  - 2026-11-30T13:19:25 screened: {"decision": "approve", "reason": "New modality: no fiber photometry recipe exists locally or downstream, and novelty.py found no registry or ledger hits for 001767. The CC0-1.0 license on published version 0.260318.1448 is confirmed, with OpenAccess. The asset download answered a one-byte range GET
  - 2026-11-30T13:37:11 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/dandi_001767_striatal_fiber_photometry_raw_f64/builder.20261130_132249_987076.jsonl", "cost": 3.9278071999999997}
  - 2026-11-30T13:44:56 download: {"rc": 0, "reason": "", "bytes": 269944247, "log": ".data/pipeline/logs/dandi_001767_striatal_fiber_photometry_raw_f64/download.20261130_133712.log"}
  - 2026-11-30T13:53:10 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/dandi_001767_striatal_fiber_photometry_raw_f64/builder.20261130_135105_718722.jsonl", "cost": 0.3520792000000001}
  - 2026-11-30T14:49:19 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/dandi_001767_striatal_fiber_photometry_raw_f64/`, `.data/logs/dandi_001767_striatal_fiber_photometry_raw_f64/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
