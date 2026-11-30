# cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: ACTRIS Cloudnet Hyytiälä (UH) RPG-FMCW-94-DP W-Band Cloud Radar Level-0 Raw Doppler Power Spectra (TotSpec, compressed signal blocks), Native Float32
- Source: https://cloudnet.fmi.fi/search/data?site=hyytiala&instrument=rpg-fmcw-94
- Why it looked promising: see `pipeline/cards/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: hyytiala_rpg94_p09_totspec_f32 ~ downstream:era5_specific_humidity_pressure_levels_f32 (distance 0.0434, loss -0.000)
- Evidence:
  - 2026-11-30T09:08:23 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_084644_996848.jsonl"}
  - 2026-11-30T09:11:46 screened: {"decision": "approve", "reason": "New modality: no cloud-radar Doppler-spectrum family exists anywhere. The only shared item is the cloudnet.fmi.fi host, used by the chm15k ceilometer recipe (different instrument and quantity). TotSpec values are native float32 linear spectral power, spanning ~1e-7
  - 2026-11-30T09:28:58 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32/builder.20261130_091730_860893.jsonl", "cost": 2.6956228}
  - 2026-11-30T10:29:22 download: {"rc": 0, "reason": "", "bytes": 2562375850, "log": ".data/pipeline/logs/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32/download.20261130_102552.log"}
  - 2026-11-30T10:40:30 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32/builder.20261130_103731_446315.jsonl", "cost": 0.38411199999999995}
  - 2026-11-30T11:26:37 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32/`, `.data/logs/cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
