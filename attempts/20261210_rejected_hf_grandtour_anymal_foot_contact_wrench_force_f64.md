# hf_grandtour_anymal_foot_contact_wrench_force_f64

- Date: 2026-12-10
- Status: rejected
- Candidate dataset: ETH RSL GrandTour Dataset (ANYmal D legged robot, 48 missions, CC BY-SA 4.0): State-Estimator Per-Foot Contact Wrench Force Estimates (LF/RF/LH/RH_FOOT_wrench_force, N, ~400 Hz), Native Float64
- Source: https://huggingface.co/datasets/leggedrobotics/grand_tour_dataset
- Why it looked promising: see `pipeline/cards/hf_grandtour_anymal_foot_contact_wrench_force_f64.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: anymal_foot_contact_wrench_force_f64 ~ local:monado_msd_valve_index_imu_f64:msd_valve_index_gyro_w_rs_s_f64 (distance 0.0297, loss -0.003)
- Evidence:
  - 2026-12-01T00:01:00 proposed: {"log": ".data/pipeline/logs/scout_64bit/scout.20261130_234827_228169.jsonl"}
  - 2026-12-01T00:03:49 screened: {"decision": "approve", "reason": "New modality: estimated foot-ground contact forces from a legged robot. novelty.py finds no match for grand_tour, anymal or leggedrobotics in recipes, registry, ledger or downstream; the only shared thing is the HF host. Licence checked: grand-tour.leggedrobotics.c
  - 2026-12-10T13:11:12 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/hf_grandtour_anymal_foot_contact_wrench_force_f64/builder.20261210_122707_404328.jsonl", "cost": 3.6079737}
  - 2026-12-10T13:19:05 download: {"rc": 0, "reason": "", "bytes": 841818758, "log": ".data/pipeline/logs/hf_grandtour_anymal_foot_contact_wrench_force_f64/download.20261210_131113.log"}
  - 2026-12-10T13:24:42 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/hf_grandtour_anymal_foot_contact_wrench_force_f64/builder.20261210_131906_241722.jsonl", "cost": 0.4883122}
  - 2026-12-10T13:46:09 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/hf_grandtour_anymal_foot_contact_wrench_force_f64/`, `.data/logs/hf_grandtour_anymal_foot_contact_wrench_force_f64/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
