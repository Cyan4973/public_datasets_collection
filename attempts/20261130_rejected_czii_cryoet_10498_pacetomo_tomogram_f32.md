# czii_cryoet_10498_pacetomo_tomogram_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: CZ CryoET Data Portal Dataset 10498 (PACE-tomo, E. coli 70S Ribosomes, EMPIAR-10985 tilt series): AreTomo3 WBP Reconstructed Cryo-Electron Tomograms (436x616x212 voxels at 10.005 Å), Native Float32 MRC
- Source: https://cryoetdataportal.czscience.com/datasets/10498
- Why it looked promising: see `pipeline/cards/czii_cryoet_10498_pacetomo_tomogram_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: pacetomo_wbp_tomogram_density_f32 ~ downstream:wmap_u_polarisation_f32 (distance 0.0264, loss +0.007)
- Evidence:
  - 2026-11-30T02:40:48 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_021312_741736.jsonl"}
  - 2026-11-30T02:44:10 screened: {"decision": "approve", "reason": "New modality: no reconstructed 3-D cryo-ET volume in corpus (novelty clean; EMDB block was license-specific). Portal submission policy states CC0 for all public data; source tilt series are EMPIAR (CC0 precedent). CloudFront MRC range GET live. Native mode-2 float3
  - 2026-11-30T02:51:28 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/czii_cryoet_10498_pacetomo_tomogram_f32/builder.20261130_024426_991520.jsonl", "cost": 1.6102460000000003}
  - 2026-11-30T03:58:24 download: {"rc": 0, "reason": "", "bytes": 911057256, "log": ".data/pipeline/logs/czii_cryoet_10498_pacetomo_tomogram_f32/download.20261130_035738.log"}
  - 2026-11-30T04:08:40 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/czii_cryoet_10498_pacetomo_tomogram_f32/builder.20261130_040638_303367.jsonl", "cost": 0.2148674}
  - 2026-11-30T04:23:13 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/czii_cryoet_10498_pacetomo_tomogram_f32/`, `.data/logs/czii_cryoet_10498_pacetomo_tomogram_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
