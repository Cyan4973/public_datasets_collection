# ivs_opar_ngs_sx_vlbi_group_delay_f64

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: IVS Geodetic VLBI 24-h S/X Sessions (NGS Card Files, OPAR Data Centre Mirror of CDDIS/IVS), 2014-2017: X-Band Observed Group Delays (ns) and Delay Rates (ps/s) per Session, Float64
- Source: https://ivscc.gsfc.nasa.gov/products-data/data.html
- Why it looked promising: see `pipeline/cards/ivs_opar_ngs_sx_vlbi_group_delay_f64.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: vlbi_x_band_group_delay_ns_f64 ~ local:mace_mp_foundation_model_weights_f64:mace_radial_mlp_weight_f64 (distance 0.0348, loss -0.001); vlbi_x_band_delay_rate_ps_per_s_f64 ~ local:nist_ur5_degradation_rtde_tcp_pose_force_f64:tcp_wrench (distance 0.0238, loss +0.008)
- Evidence:
  - 2026-11-30T16:26:47 proposed: {"log": ".data/pipeline/logs/scout_64bit/scout.20261130_160909_298485.jsonl"}
  - 2026-11-30T16:29:24 screened: {"decision": "approve", "reason": "Geodetic VLBI is a new modality: novelty.py found no URL, registry or downstream match. OPAR listings are live (ngs/2015 returned 200; a 1-byte range GET on 19DEC05XE_N005.gz returned 206). I counted 202/184/154/158 X[AE] sessions for 2014-2017, matching the card.
  - 2026-11-30T16:50:48 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/ivs_opar_ngs_sx_vlbi_group_delay_f64/builder.20261130_163845_445085.jsonl", "cost": 2.709733499999999}
  - 2026-11-30T16:56:01 download: {"rc": 0, "reason": "", "bytes": 480565562, "log": ".data/pipeline/logs/ivs_opar_ngs_sx_vlbi_group_delay_f64/download.20261130_165049.log"}
  - 2026-11-30T17:05:32 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/ivs_opar_ngs_sx_vlbi_group_delay_f64/builder.20261130_165909_561875.jsonl", "cost": 0.8193690000000002}
  - 2026-11-30T17:18:41 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/ivs_opar_ngs_sx_vlbi_group_delay_f64/`, `.data/logs/ivs_opar_ngs_sx_vlbi_group_delay_f64/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
