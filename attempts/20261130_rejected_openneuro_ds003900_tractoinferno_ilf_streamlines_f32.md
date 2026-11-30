# openneuro_ds003900_tractoinferno_ilf_streamlines_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: TractoInferno (OpenNeuro ds003900) RBX-flow Left Inferior Longitudinal Fasciculus Tractography Streamline Point Coordinates, Native Float32 TrackVis .trk
- Source: https://openneuro.org/datasets/ds003900
- Why it looked promising: see `pipeline/cards/openneuro_ds003900_tractoinferno_ilf_streamlines_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: tractoinferno_ilf_l_streamline_xyz_f32 ~ downstream:photon_pt._0 (distance 0.0342, loss +0.005)
- Evidence:
  - 2026-11-30T01:23:00 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_010938_513184.jsonl"}
  - 2026-11-30T01:26:00 screened: {"decision": "approve", "reason": "New modality: dMRI tractography streamline polylines. The local OpenNeuro families are other datasets and voxel/volume products, and novelty matches nothing in the registry or downstream. The only 'trk' hits are incidental substrings: the downstream h1_ntrk* famili
  - 2026-11-30T01:45:23 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/openneuro_ds003900_tractoinferno_ilf_streamlines_f32/builder.20261130_013753_390661.jsonl", "cost": 1.5390366000000004}
  - 2026-11-30T02:52:49 download: {"rc": 0, "reason": "", "bytes": 578229638, "log": ".data/pipeline/logs/openneuro_ds003900_tractoinferno_ilf_streamlines_f32/download.20261130_025129.log"}
  - 2026-11-30T02:58:44 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/openneuro_ds003900_tractoinferno_ilf_streamlines_f32/builder.20261130_025352_180166.jsonl", "cost": 0.2602222}
  - 2026-11-30T03:23:47 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/openneuro_ds003900_tractoinferno_ilf_streamlines_f32/`, `.data/logs/openneuro_ds003900_tractoinferno_ilf_streamlines_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
