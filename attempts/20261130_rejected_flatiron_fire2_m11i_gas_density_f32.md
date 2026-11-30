# flatiron_fire2_m11i_gas_density_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: FIRE-2 Public Release (Gizmo MFM Cosmological Zoom-in m11i_res7100): Per-Particle Gas Mass Density (PartType0/Density) per Snapshot, Native Float32 HDF5
- Source: https://flathub.flatironinstitute.org/fire
- Why it looked promising: see `pipeline/cards/flatiron_fire2_m11i_gas_density_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: gas_density_f32 ~ downstream:era5_specific_humidity_pressure_levels_f32 (distance 0.0495, loss +0.008)
- Evidence:
  - 2026-11-30T10:03:18 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_094845_706307.jsonl"}
  - 2026-11-30T10:43:38 screened: {"decision": "approve", "reason": "New source and regime: per-particle meshless (Gizmo MFM) gas density with more than 12 decades of range in particle order. Existing sim_fluid_field families are grid/mesh solvers, and nbody_particle_positions holds positions only. No URL or term matches anywhere. T
  - 2026-11-30T11:11:16 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/flatiron_fire2_m11i_gas_density_f32/builder.20261130_110207_232790.jsonl", "cost": 1.9217051999999997}
  - 2026-11-30T11:16:16 download: {"rc": 0, "reason": "", "bytes": 470923836, "log": ".data/pipeline/logs/flatiron_fire2_m11i_gas_density_f32/download.20261130_111326.log"}
  - 2026-11-30T11:20:22 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/flatiron_fire2_m11i_gas_density_f32/builder.20261130_111709_350774.jsonl", "cost": 0.31039420000000006}
  - 2026-11-30T11:51:31 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/flatiron_fire2_m11i_gas_density_f32/`, `.data/logs/flatiron_fire2_m11i_gas_density_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
