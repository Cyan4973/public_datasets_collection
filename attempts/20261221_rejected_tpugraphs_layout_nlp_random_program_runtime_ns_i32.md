# tpugraphs_layout_nlp_random_program_runtime_ns_i32

- Date: 2026-12-21
- Status: rejected
- Candidate dataset: Google TpuGraphs v0 (CC BY 4.0), Layout:NLP:Random Collection: Measured TPU Execution Time in Integer Nanoseconds of Each Compiled Layout Configuration of a Full NLP Model Computation Graph (config_runtime), Train+Validation Graphs, One Graph per Sample, Int32 (Publisher-Documented int32, Stored as int64)
- Source: https://github.com/google-research-datasets/tpu_graphs
- Why it looked promising: see `pipeline/cards/tpugraphs_layout_nlp_random_program_runtime_ns_i32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: config_runtime_ns_i32 ~ tr_ood:pfam_profile_hmm_match_emissions_f32 (fdist 0.1108, d_bf 0.0061, c_top3 0.0149, gap -0.29% vs -0.79%)
- Evidence:
  - 2026-12-21T08:55:24 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261221_083151_384073.jsonl"}
  - 2026-12-21T08:56:29 screened: {"decision": "approve", "reason": "New quantity: whole-program TPU runtimes in integer ns over random layout configurations. No local or downstream hits for tpugraphs/config_runtime; the nearest vocabulary type is uci_sgemm_gpu_runtimes_f32 (2-decimal ms floats). CC BY 4.0 LICENSE sits at the same C
  - 2026-12-21T09:09:16 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/tpugraphs_layout_nlp_random_program_runtime_ns_i32/builder.20261221_085630_037263.jsonl", "cost": 1.2112615999999998}
  - 2026-12-21T09:13:50 download: {"rc": 0, "reason": "", "bytes": 51576779, "log": ".data/pipeline/logs/tpugraphs_layout_nlp_random_program_runtime_ns_i32/download.20261221_090917.log"}
  - 2026-12-21T09:15:10 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/tpugraphs_layout_nlp_random_program_runtime_ns_i32/builder.20261221_091351_919586.jsonl", "cost": 0.25539}
  - 2026-12-21T09:15:43 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/tpugraphs_layout_nlp_random_program_runtime_ns_i32/`, `.data/logs/tpugraphs_layout_nlp_random_program_runtime_ns_i32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
