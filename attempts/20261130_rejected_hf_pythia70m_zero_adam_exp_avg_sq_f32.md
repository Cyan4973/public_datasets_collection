# hf_pythia70m_zero_adam_exp_avg_sq_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: EleutherAI Pythia-70M (v1 and deduped-v1) Final-Step GPT-NeoX/DeepSpeed ZeRO-1 Optimizer Shards: Adam Second-Moment (exp_avg_sq) Partitions, Native Float32
- Source: https://huggingface.co/EleutherAI/neox-ckpt-pythia-70m-v1
- Why it looked promising: see `pipeline/cards/hf_pythia70m_zero_adam_exp_avg_sq_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: pythia70m_adam_exp_avg_sq_f32 ~ local:fermi_lat_weekly_photon_events_f32:lat_photon_phi_f32 (distance 0.0195, loss +0.004)
- Evidence:
  - 2026-11-30T08:10:34 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_075505_227481.jsonl"}
  - 2026-11-30T08:14:48 screened: {"decision": "approve", "reason": "This is a new quantity: no optimizer_moment_state family exists. The only nearby registry entry is the 16-bit Pythia weights rejection, which is a different tensor role and width. Both pinned .pt files answer one-byte range GETs with 206. The payload is native f32
  - 2026-11-30T08:29:20 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/hf_pythia70m_zero_adam_exp_avg_sq_f32/builder.20261130_081449_054451.jsonl", "cost": 2.2625432000000005}
  - 2026-11-30T08:34:28 download: {"rc": 0, "reason": "", "bytes": 564214084, "log": ".data/pipeline/logs/hf_pythia70m_zero_adam_exp_avg_sq_f32/download.20261130_082921.log"}
  - 2026-11-30T09:02:40 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/hf_pythia70m_zero_adam_exp_avg_sq_f32/builder.20261130_083940_835637.jsonl", "cost": 0.8749508}
  - 2026-11-30T09:54:15 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/hf_pythia70m_zero_adam_exp_avg_sq_f32/`, `.data/logs/hf_pythia70m_zero_adam_exp_avg_sq_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
