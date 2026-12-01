# hf_openhrf_dartmouth_usct_3d_kwave_rf_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Open-H-RF Dartmouth Ring-Array Ultrasound Computed Tomography (USCT) of Digital Breast Phantoms, 3D k-Wave Simulations: Single-Transmit Channel Waveforms (256-element 110.9 mm ring, 1.5 MHz toneburst, 2161 samples at 12 MHz), Native Float32
- Source: https://huggingface.co/datasets/nvidia/Open-H-RF/tree/main/dartmouth-uct
- Why it looked promising: see `pipeline/cards/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: usct3d_ring256_single_tx_rf_f32 ~ downstream:gencast_transformer_ffn_weight_f32 (distance 0.0345, loss +0.009)
- Evidence:
  - 2026-11-30T17:51:58 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_173859_220990.jsonl"}
  - 2026-11-30T17:53:32 screened: {"decision": "approve", "reason": "No USCT, ring-array or k-Wave material exists locally or downstream. The dartmouth-uct README says CC BY 4.0 and confirms that the 3D-sim RF is the native float32 simulation output, while the 2D-sim RF is fp16-faithful. The 3D file answered a range GET with 206. Th
  - 2026-11-30T18:05:01 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32/builder.20261130_175333_096716.jsonl", "cost": 2.9747982000000004}
  - 2026-11-30T18:09:16 download: {"rc": 0, "reason": "", "bytes": 702770252, "log": ".data/pipeline/logs/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32/download.20261130_180502.log"}
  - 2026-11-30T18:21:04 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32/builder.20261130_181137_978438.jsonl", "cost": 0.9958138}
  - 2026-11-30T18:42:11 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32/`, `.data/logs/hf_openhrf_dartmouth_usct_3d_kwave_rf_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
