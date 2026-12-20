# craam_openvlf_awesome_narrowband_phase_f32

- Date: 2026-12-20
- Status: rejected
- Candidate dataset: CRAAM Open VLF (AWS Open Data, 'no restrictions'): Stanford AWESOME VLF Receiver Narrowband Transmitter Phase (MSK-demodulated, 1 Hz, degrees wrapped to +/-180) from the CRAAM Brazil B1 Station, One Transmitter-Channel-Day MAT File per Sample, Native Float32
- Source: https://registry.opendata.aws/craam-open-vlf/
- Why it looked promising: see `pipeline/cards/craam_openvlf_awesome_narrowband_phase_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: awesome_b1_narrowband_phase_deg_f32 ~ local:weatherbench2_era5_pressure_level_fields_f32:era5_v_wind_pressure_levels_f32 (fdist 0.0141, d_bf 0.0453, c_top3 0.0455, gap -2.23% vs -0.0%)
- Evidence:
  - 2026-12-20T05:29:28 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261220_051013_596853.jsonl"}
  - 2026-12-20T05:31:51 screened: {"decision": "approve", "reason": "New modality: VLF transmitter narrowband phase. No recipe, registry or downstream match (the only hit, 'narrowband' in Umbra SAR, is unrelated). License 'There are no restrictions on the use of this data.' was confirmed in the AWS open-data-registry YAML for craam-
  - 2026-12-20T05:54:17 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/craam_openvlf_awesome_narrowband_phase_f32/builder.20261220_053152_198886.jsonl", "cost": 1.6789528000000002}
  - 2026-12-20T05:54:49 download: {"rc": 0, "reason": "", "bytes": 168018758, "log": ".data/pipeline/logs/craam_openvlf_awesome_narrowband_phase_f32/download.20261220_055418.log"}
  - 2026-12-20T05:58:15 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/craam_openvlf_awesome_narrowband_phase_f32/builder.20261220_055450_116157.jsonl", "cost": 0.4649632000000001}
  - 2026-12-20T05:59:04 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/craam_openvlf_awesome_narrowband_phase_f32/`, `.data/logs/craam_openvlf_awesome_narrowband_phase_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
