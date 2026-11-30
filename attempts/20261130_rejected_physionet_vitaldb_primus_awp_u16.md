# physionet_vitaldb_primus_awp_u16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: VitalDB (PhysioNet, CC BY 4.0): Draeger Primus Anesthesia-Ventilator Airway Pressure (AWP) Waveforms, 62.5 Hz, Native UInt16 ADC Codes from .vital Files
- Source: https://physionet.org/content/vitaldb/1.0.0/
- Why it looked promising: see `pipeline/cards/physionet_vitaldb_primus_awp_u16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: primus_awp_wave_code_u16 ~ local:zenodo_flir_vue_iceberg_thermal_u16:flir_raw_counts_u16 (distance 0.0493, loss -0.010)
- Evidence:
  - 2026-11-30T00:38:00 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_002826_537541.jsonl"}
  - 2026-11-30T00:40:36 screened: {"decision": "approve", "reason": "New quantity: mechanical-ventilation airway-pressure waveform, with no ventilator family locally or downstream (novelty.py finds only the same host and an unrelated covid ventilator-count match). CC BY 4.0 confirmed in LICENSE.txt and the open access policy. A one-
  - 2026-11-30T00:50:44 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/physionet_vitaldb_primus_awp_u16/builder.20261130_004037_401263.jsonl", "cost": 2.235635}
  - 2026-11-30T01:34:15 download: {"rc": 0, "reason": "", "bytes": 1747795734, "log": ".data/pipeline/logs/physionet_vitaldb_primus_awp_u16/download.20261130_013055.log"}
  - 2026-11-30T02:03:49 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/physionet_vitaldb_primus_awp_u16/builder.20261130_013549_427136.jsonl", "cost": 1.1916436000000001}
  - 2026-11-30T02:50:23 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/physionet_vitaldb_primus_awp_u16/`, `.data/logs/physionet_vitaldb_primus_awp_u16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
