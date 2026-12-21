# stockfish_nnue_halfkav2_ft_weights_i16

- Date: 2026-12-20
- Status: rejected
- Candidate dataset: Stockfish NNUE HalfKAv2 (non-hm) feature-transformer weights, native int16 [45056 features][512 neurons], one sample per distinct net tensor
- Source: official-stockfish/networks at commit 156a8da79636dd62b7c226b39f774d9fab3b221f (CC0-1.0, LICENSE and README sha256-pinned); 17 nets with version 0x7af32f20, arch 0x3c103e72, FT 0x5f2348b8, fetched as commit-pinned raw.githubusercontent.com byte ranges (784,373,761 B downloaded in 75 s)
- Why it looked promising: a new modality (quantized neural-network weights) at the native int16 width, permissive license, cheap ranged download, and a sibling of the accepted stockfish_nnue_halfkav2hm_psqt_weights_i32 family
- Failure class: not novel at the byte level (Strict v2 clone)
- What happened: build and verify succeeded and gate.py passed (7 distinct tensors, 161,480,704 values, 322,961,408 B; 2 exact and 8 near duplicates dropped with a ±4 / 0.45 rule; highest within-±4 fraction among kept pairs 0.3699). tools/autocollect/strict_v2.py gate classified the single primary series as a clone of local:zenodo_v16_nb_iot_sigmf_ci16:v16_nb_iot_iq_ci16: fdist 0.1447 < 0.15, d_bf 0.0024 < 0.05, c_top3 0.0088 < 0.10, gaps -1.01% / -0.11% (both at parity). Verdict WEAK, redundant=true. The weights behave like i.i.d. Laplacian small integers, and OpenZL treats them like noisy RF IQ int16 (best_bf 2.29 vs 2.29, top op zl.sparse_num for both).
- Evidence: /tmp/autocollect/stockfish_nnue_halfkav2_ft_weights_i16/strict.json; next non-clone neighbours: tr_ood m3d_iwr6843_hsi_adc_iq_i16 (fdist 0.235), itslive_l8_pair_vx/vy_i16 (0.28-0.29)
- Logs: .data/logs/stockfish_nnue_halfkav2_ft_weights_i16/build.latest.log, verify.latest.log; .data/pipeline/logs/stockfish_nnue_halfkav2_ft_weights_i16/download.20261220_203741.log
- Decision: abandoned before the judge. The driver auto-rejects WEAK verdicts, and the data is already the native tensor, so no legitimate representation change exists.
- Retry conditions: only if Strict v2 stops classifying the tensor as a clone (for example a recalibrated feature library or a removed v16_nb_iot family), or with a different NNUE tensor whose bytes measurably differ under Strict v2 (for example int8 layer-stack weights at 8-bit, after a Strict v2 check on a small probe before a full build). HalfKAv2_hm FT int16 tensors are expected to be clones as well.
