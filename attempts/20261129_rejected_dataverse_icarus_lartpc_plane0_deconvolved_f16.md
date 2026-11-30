# dataverse_icarus_lartpc_plane0_deconvolved_f16

- Date: 2026-11-29
- Status: rejected
- Candidate dataset: ICARUS Liquid-Argon TPC Simulated BNB Neutrino Events: First-Induction-Plane (plane0) Deconvolved Wire-Signal Frames 1024 wires x 2112 ticks, Native IEEE Float16 HDF5 (Harvard Dataverse QNAEDV, CC0)
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/QNAEDV
- Why it looked promising: see `pipeline/cards/dataverse_icarus_lartpc_plane0_deconvolved_f16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: deconvolved_signal_f16 ~ downstream:susy_lepton1_eta (distance 0.0135, loss +0.029)
- Evidence:
  - 2026-11-29T22:29:19 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261129_221025_970321.jsonl"}
  - 2026-11-29T22:31:42 screened: {"decision": "approve", "reason": "New modality at an underrepresented width: native IEEE f16 LArTPC wire x tick deconvolved signal, with no match locally or downstream. CC0 confirmed on Dataverse, 0 restricted files, datafile range GET answers 206. Bounded range extraction of about 30 plane0 .h5 me
  - 2026-11-29T22:53:13 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/dataverse_icarus_lartpc_plane0_deconvolved_f16/builder.20261129_223229_360747.jsonl", "cost": 2.9768164}
  - 2026-11-29T23:02:16 download: {"rc": 0, "reason": "", "bytes": 639714662, "log": ".data/pipeline/logs/dataverse_icarus_lartpc_plane0_deconvolved_f16/download.20261129_225314.log"}
  - 2026-11-29T23:15:25 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/dataverse_icarus_lartpc_plane0_deconvolved_f16/builder.20261129_230617_587941.jsonl", "cost": 0.49266679999999996}
  - 2026-11-29T23:27:14 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/dataverse_icarus_lartpc_plane0_deconvolved_f16/`, `.data/logs/dataverse_icarus_lartpc_plane0_deconvolved_f16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
