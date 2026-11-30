# gdr_egs_collab_cassm_shot_gather_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: DOE EGS Collab Experiment 1 (SURF 4850 ft, Enhanced Geothermal Testbed) Continuous Active-Source Seismic Monitoring (CASSM): Stacked Piezoelectric-Source Crosswell Shot Gathers, 96 Channels x 9600 Samples at 48 kHz, Native Float32 SEG-2
- Source: https://gdr.openei.org/submissions/1368
- Why it looked promising: see `pipeline/cards/gdr_egs_collab_cassm_shot_gather_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: cassm_shot_gather_f32 ~ downstream:wmap_temperature_f32 (distance 0.0414, loss +0.008)
- Evidence:
  - 2026-11-30T05:08:26 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_044817_965380.jsonl"}
  - 2026-11-30T05:17:16 screened: {"decision": "approve", "reason": "Novel: novelty.py finds no URL or term match apart from the card itself. The GDR host match is the unrelated FORGE drilling f64 staging recipe. The license is explicitly CC BY 4.0 on GDR submission 1368: I fetched the page and it shows license creativecommons.org/l
  - 2026-11-30T06:00:49 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/gdr_egs_collab_cassm_shot_gather_f32/builder.20261130_053631_531578.jsonl", "cost": 2.7836930000000004}
  - 2026-11-30T06:02:53 download: {"rc": 0, "reason": "", "bytes": 179433114, "log": ".data/pipeline/logs/gdr_egs_collab_cassm_shot_gather_f32/download.20261130_060049.log"}
  - 2026-11-30T06:15:13 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/gdr_egs_collab_cassm_shot_gather_f32/builder.20261130_061356_448324.jsonl", "cost": 0.2035094}
  - 2026-11-30T06:33:22 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/gdr_egs_collab_cassm_shot_gather_f32/`, `.data/logs/gdr_egs_collab_cassm_shot_gather_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
