# darts_apollo17_lspe_listening_geophone_u8

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Apollo 17 Lunar Seismic Profiling Experiment (LSPE) Passive Listening Mode 1976-1977: Native 7-bit Geophone Samples (4 Geophones, ~118 sps) from ISAS/JAXA DARTS High-Bit-Rate Work Tapes, UInt8
- Source: https://darts.isas.jaxa.jp/en/datasets/darts:apollo-pse-data/
- Why it looked promising: see `pipeline/cards/darts_apollo17_lspe_listening_geophone_u8.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: lspe_geophone_7bit_u8 ~ local:mpc_modis_mod21a2_tes_emissivity_u8:modis_mod21a2_8day_emis32_u8 (distance 0.0486, loss -0.098)
- Evidence:
  - 2026-11-30T18:24:59 proposed: {"log": ".data/pipeline/logs/scout_8bit/scout.20261130_180210_631556.jsonl"}
  - 2026-11-30T18:27:51 screened: {"decision": "approve", "reason": "New source and instrument: Apollo 17 LSPE geophones in passive listening mode, 7-bit, ~118 sps, from the ISAS/JAXA DARTS restored work tapes. This archive is not used anywhere in the corpus. The only lunar seismic family is the 16-bit PSE long-period recipe, and no
  - 2026-11-30T18:40:37 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/darts_apollo17_lspe_listening_geophone_u8/builder.20261130_183013_128673.jsonl", "cost": 2.3120208000000004}
  - 2026-11-30T18:54:57 download: {"rc": 0, "reason": "", "bytes": 545464208, "log": ".data/pipeline/logs/darts_apollo17_lspe_listening_geophone_u8/download.20261130_185134.log"}
  - 2026-11-30T19:03:18 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/darts_apollo17_lspe_listening_geophone_u8/builder.20261130_190025_417709.jsonl", "cost": 0.34293960000000007}
  - 2026-11-30T19:32:31 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/darts_apollo17_lspe_listening_geophone_u8/`, `.data/logs/darts_apollo17_lspe_listening_geophone_u8/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
