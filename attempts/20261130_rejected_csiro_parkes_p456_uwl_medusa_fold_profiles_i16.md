# csiro_parkes_p456_uwl_medusa_fold_profiles_i16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: CSIRO Parkes Pulsar Timing Array (P456) UWL/Medusa Fold-Mode PSRFITS Pulse-Profile Cubes (1024 phase bins x 640 x 1 MHz channels x AABBCRCI), Native Int16
- Source: https://data.csiro.au/dap/ws/v2/collections?q=%22Parkes%20observations%20for%20project%20P456%22
- Why it looked promising: see `pipeline/cards/csiro_parkes_p456_uwl_medusa_fold_profiles_i16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: parkes_uwl_fold_aa_i16 ~ downstream:hyg_star_absolute_mag_mmag_i16 (distance 0.047, loss +0.013); parkes_uwl_fold_bb_i16 ~ downstream:hyg_star_absolute_mag_mmag_i16 (distance 0.0266, loss +0.017); parkes_uwl_fold_cr_i16 ~ downstream:hyg_star_absolute_mag_mmag_i16 (distance 0.037, loss +0.002); parkes_uwl_fold_ci_i16 ~ downstream:hyg_star_absolute_mag_mmag_i16 (distance 0.0306, loss +0.002)
- Evidence:
  - 2026-11-30T06:54:27 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_062739_180754.jsonl"}
  - 2026-11-30T06:57:51 screened: {"decision": "approve", "reason": "Fold-mode int16 pulse-profile cubes are a different mode, quantity and width from the accepted 8-bit P1018 search-mode recipe. Collection 39958 states CC BY 4.0 with public access, the same terms as the accepted Parkes recipe, and a range GET on the data endpoint r
  - 2026-11-30T07:50:33 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/csiro_parkes_p456_uwl_medusa_fold_profiles_i16/builder.20261130_070853_465498.jsonl", "cost": 5.825046600000001}
  - 2026-11-30T08:15:35 download: {"rc": 0, "reason": "", "bytes": 391812551, "log": ".data/pipeline/logs/csiro_parkes_p456_uwl_medusa_fold_profiles_i16/download.20261130_080538.log"}
  - 2026-11-30T08:21:28 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/csiro_parkes_p456_uwl_medusa_fold_profiles_i16/builder.20261130_081654_067596.jsonl", "cost": 0.3759628}
  - 2026-11-30T08:57:08 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/csiro_parkes_p456_uwl_medusa_fold_profiles_i16/`, `.data/logs/csiro_parkes_p456_uwl_medusa_fold_profiles_i16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
