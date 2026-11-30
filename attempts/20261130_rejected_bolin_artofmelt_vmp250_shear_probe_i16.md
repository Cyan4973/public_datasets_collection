# bolin_artofmelt_vmp250_shear_probe_i16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Bolin Centre ARTofMELT 2023 (Arctic Ocean, Fram Strait pack ice): Rockland VMP250-IR Vertical Microstructure Profiler Raw Ocean-Turbulence Shear-Probe Signals (sh1/sh2, 512 Hz), Native Int16 ADC Codes from ODAS .p Files
- Source: https://bolin.su.se/data/oden-artofmelt-2023-vmp-raw
- Why it looked promising: see `pipeline/cards/bolin_artofmelt_vmp250_shear_probe_i16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: vmp250_shear_probe_adc_i16 ~ downstream:esc50_environmental_audio_i16 (distance 0.0401, loss +0.002)
- Evidence:
  - 2026-11-30T12:16:56 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_114926_684079.jsonl"}
  - 2026-11-30T12:21:07 screened: {"decision": "approve", "reason": "New modality: no ocean-microstructure or shear-probe family exists at any width (novelty.py only finds unrelated 'turbulence' hits: PDEBench CFD and ESO AO, both f32). The landing page states CC BY 4.0 for the dataset (checked). The zip answers HEAD 200 with Conten
  - 2026-11-30T12:32:00 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/bolin_artofmelt_vmp250_shear_probe_i16/builder.20261130_122139_689413.jsonl", "cost": 2.034231599999999}
  - 2026-11-30T12:33:29 download: {"rc": 0, "reason": "", "bytes": 901019628, "log": ".data/pipeline/logs/bolin_artofmelt_vmp250_shear_probe_i16/download.20261130_123201.log"}
  - 2026-11-30T13:06:04 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/bolin_artofmelt_vmp250_shear_probe_i16/builder.20261130_123330_076598.jsonl", "cost": 0.7582038}
  - 2026-11-30T13:33:45 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/bolin_artofmelt_vmp250_shear_probe_i16/`, `.data/logs/bolin_artofmelt_vmp250_shear_probe_i16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
