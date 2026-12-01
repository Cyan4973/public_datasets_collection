# mhkdr_unh_tdp_crossflow_blade_strain_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: UNH/AMEC Tidal Turbine Deployment Platform (Memorial Bridge, Piscataqua River) Fall 2022: In-Situ Rotating-Blade Foil Strain-Gauge Microstrain of a 4-Blade Crossflow (H-Darrieus) Tidal Turbine, 8 Spanwise Gauges at 64 Hz, Float32
- Source: https://mhkdr.openei.org/submissions/569
- Why it looked promising: see `pipeline/cards/mhkdr_unh_tdp_crossflow_blade_strain_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: blade_strain_f32 ~ downstream:cms__collection2._0.FatJet_area (distance 0.0411, loss -0.048)
- Evidence:
  - 2026-11-30T19:57:21 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_193849_805846.jsonl"}
  - 2026-11-30T19:59:10 screened: {"decision": "approve", "reason": "New modality: in-situ strain on a rotating tidal-turbine blade, from a new archive (MHKDR), with no URL or registry match. The existing strain families (GW detector strain, fibre DSS, borehole strain) are different regimes. I confirmed the CC BY 4.0 JSON-LD license
  - 2026-11-30T20:08:12 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/mhkdr_unh_tdp_crossflow_blade_strain_f32/builder.20261130_195911_401630.jsonl", "cost": 2.002242}
  - 2026-11-30T20:12:49 download: {"rc": 0, "reason": "", "bytes": 382530344, "log": ".data/pipeline/logs/mhkdr_unh_tdp_crossflow_blade_strain_f32/download.20261130_201115.log"}
  - 2026-11-30T20:26:23 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/mhkdr_unh_tdp_crossflow_blade_strain_f32/builder.20261130_201710_305792.jsonl", "cost": 1.1083587999999998}
  - 2026-11-30T20:45:28 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/mhkdr_unh_tdp_crossflow_blade_strain_f32/`, `.data/logs/mhkdr_unh_tdp_crossflow_blade_strain_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
