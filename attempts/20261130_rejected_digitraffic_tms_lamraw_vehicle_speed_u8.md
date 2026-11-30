# digitraffic_tms_lamraw_vehicle_speed_u8

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Fintraffic Digitraffic Road TMS (LAM) Raw Per-Vehicle Records: Inductive-Loop Spot Speed of Every Passing Vehicle (integer km/h) per Station-Day, Finnish Road Network 2024, UInt8
- Source: https://www.digitraffic.fi/en/road-traffic/lam/
- Why it looked promising: see `pipeline/cards/digitraffic_tms_lamraw_vehicle_speed_u8.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: tms_vehicle_speed_u8 ~ local:hprc_revio_fiberseq_hifi_pulse_width_u8:hifi_forward_pulse_width_codecv1_u8 (distance 0.0451, loss +0.000)
- Evidence:
  - 2026-11-30T00:53:51 proposed: {"log": ".data/pipeline/logs/scout_8bit/scout.20261130_003801_837094.jsonl"}
  - 2026-11-30T00:54:54 screened: {"decision": "approve", "reason": "New source and new quantity: per-vehicle roadside induction-loop spot speeds. No URL match in novelty.py. The only related family is digitraffic_rata_train_gps_speed_u8, which holds onboard-GPS speed profiles of trains: smooth signals from a different service. Thes
  - 2026-11-30T01:04:59 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/digitraffic_tms_lamraw_vehicle_speed_u8/builder.20261130_005454_615866.jsonl", "cost": 1.5788260000000003}
  - 2026-11-30T02:40:48 download: {"rc": 0, "reason": "", "bytes": 713967904, "log": ".data/pipeline/logs/digitraffic_tms_lamraw_vehicle_speed_u8/download.20261130_023227.log"}
  - 2026-11-30T02:48:19 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/digitraffic_tms_lamraw_vehicle_speed_u8/builder.20261130_024049_373594.jsonl", "cost": 0.8369622}
  - 2026-11-30T02:52:30 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/digitraffic_tms_lamraw_vehicle_speed_u8/`, `.data/logs/digitraffic_tms_lamraw_vehicle_speed_u8/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
