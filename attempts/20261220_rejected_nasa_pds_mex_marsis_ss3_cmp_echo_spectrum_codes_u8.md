# nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8

- Date: 2026-12-20
- Status: rejected
- Candidate dataset: Mars Express MARSIS Subsurface Sounding Mode SS3 Tracking, On-Board Compressed (CMP) EDR: Native 8-bit Block-Floating-Point Sign-Magnitude Mantissa Codes of the Doppler-Processed Echo Spectrum (REAL_ECHO_ZERO_F1_DIP, zero-Doppler filter, band F1, dipole, 512 bins per frame), One Orbit Product per Sample, 2005-2019 (PDS Geosciences Node), UInt8
- Source: https://pds-geosciences.wustl.edu/missions/mars_express/marsis.htm
- Why it looked promising: see `pipeline/cards/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: marsis_ss3_trk_cmp_real_echo_zero_f1_dip_u8 ~ local:hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8:deepseek_v3_0324_shared_expert_down_proj_fp8_e4m3_codes_u8 (fdist 0.1388, d_bf 0.0478, c_top3 0.0484, gap -0.02% vs -0.05%)
- Evidence:
  - 2026-12-20T02:04:46 proposed: {"log": ".data/pipeline/logs/scout_8bit/scout.20261220_014547_277392.jsonl"}
  - 2026-12-20T02:06:20 screened: {"decision": "approve", "reason": "New instrument for the corpus: no marsis/mex-m-marsis match in datasets/, staging/, the registry, the ledger or downstream. It is a different representation from SHARAD i8, which is time-domain two's-complement ADC data; this is an on-board FFT spectrum in block-fl
  - 2026-12-20T02:28:12 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8/builder.20261220_020621_606878.jsonl", "cost": 2.240586799999999}
  - 2026-12-20T02:38:14 download: {"rc": 0, "reason": "", "bytes": 1023489381, "log": ".data/pipeline/logs/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8/download.20261220_022813.log"}
  - 2026-12-20T02:41:27 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8/builder.20261220_023952_949196.jsonl", "cost": 0.3183772}
  - 2026-12-20T02:41:58 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8/`, `.data/logs/nasa_pds_mex_marsis_ss3_cmp_echo_spectrum_codes_u8/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
