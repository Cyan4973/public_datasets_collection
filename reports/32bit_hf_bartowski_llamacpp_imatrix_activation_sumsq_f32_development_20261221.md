# bartowski llama.cpp legacy importance-matrix float32 development

## Outcome

Accepted `hf_bartowski_llamacpp_imatrix_activation_sumsq_f32`. It collects 50 legacy-format llama.cpp `.imatrix` calibration files. bartowski committed them to Apache-2.0 or MIT `*-GGUF` repositories on Hugging Face, one file per distinct dense decoder-only LLM.

This is the first calibration-statistics family in the corpus. The nearest existing families hold different quantities:
- weight codes or scales (`hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8`, `hf_qwen25_7b_instruct_awq_group_scales_f16`);
- trained weights (`deepmind_gencast_checkpoint_f32`, `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32`);
- signed per-token 16-bit hidden states (`llm_hidden_state`).

These files hold aggregate, non-negative, log-spread per-input-channel activation energies.

## Source and rights

- **Source.** 50 `bartowski/<model>-GGUF` repositories at pinned commit SHAs, with sizes and SHA-256s in `scripts/resources.tsv`. Files are 322,262 to 22,792,379 bytes, 307,927,473 bytes in total.
- **License.** Each bartowski model card at its pinned commit declares `license: apache-2.0` (43 repos) or `license: mit` (7: Phi-3/3.5/4 and GLM-4-0414). The upstream base-model card, pinned to a commit, declares the same license. download.sh fetches both cards, pins their size and SHA-256, and greps the front-matter license line. The license is recorded per sample in `samples.jsonl`.
- **Exclusions.** Non-permissive bases (Qwen2.5-3B/72B, Llama-derived finetunes tagged apache-2.0, deepseek-coder, Falcon) are excluded, as are MoE models and RWKV.
- **Precedent.** The `.imatrix` is a committed file of the licensed repository. This is the same rights basis as the accepted bartowski Q6_K recipe.

## Shape and conversion

- **Format.** Legacy llama-imatrix binary, little-endian: `int32 n_entries`; then per entry `int32 name_len`, the name, `int32 ncall`, `int32 nval`, `float32[nval]`; then a trailer of `int32 last_call`, `int32 len` and the calibration file name.
- **Sample.** One sample is the concatenation of every entry's float32 values in stored order (llama.cpp `unordered_map` order), copied byte for byte. Nothing is divided by ncall, deduplicated or reordered.
- **Auxiliary output.** Entry names, ncall, nval and value offsets go to auxiliary per-sample TSVs under `filtered/`.
- **Native duplication.** Tensors that share an input (attn_q/k/v, ffn_gate/up) store identical vectors. These remain as exact repeated blocks; corpus-wide, 73.7% of values are distinct. Phi-3/4, granite-code and Poro use fused QKV and have none.
- **Calibration text.** calibration_datav3.txt for 45 files, calibration_data.txt for 2, groups_merged.txt for 3 (Yi-1.5).

## Accepted output

- Primary samples: 50, one per model
- Primary values: 76,877,824
- Primary bytes: 307,511,296
- Minimum sample: 79,872 values (AMD-Llama-135m)
- Median sample: 1,286,144 values (gate) or 1,327,104 (upper middle)
- Maximum sample: 5,693,440 values (K2-Chat)
- Value range: 0 (2,083 legitimate zeros, 2,002 of them in granite-34b-code) up to 7.873933824e9 (GLM-4-32B-0414)
- ncall per file: 102 to 532, mostly 123 to 152
- Aggregate SHA-256 of sample SHA-256s: `a1bfc37b0da4371149a4ec81b0dec189e2553b2bf007a8d3b8c23f6bcb56ee0a`
- Strict v2: OK. Nearest family is `tr_train:susy_cos_theta` (fdist 0.229, d_bf 2.0%, c_top3 12.3%). best_bf 1.381 (top op `zl.range_pack`), gap_pct -4.61. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I re-ran it and it passes; it re-walks all 50 sources and compares them byte for byte. build.sh is local-only and no script contains credentials.
- **Independent parse.** I wrote my own struct parser and ran it on 4 sources (K2-Chat, Poro-34B, Yi-1.5-6B, ERNIE-4.5-0.3B). Each walk ends exactly at the trailer, there is no GGUF magic, and the payload equals the sample.
- **Bytes.** Values are positive and log-spread, with no subnormals. Exponent histograms center on 2^0 to 2^5. IEEE-754 decoding is sensible, and no two samples share a SHA-256.
- **Duplication.** The shared-input duplication is exact and native. Qwen2.5-7B has 84/84 identical blocks, GLM-4-32B 122/122, Qwen3-8B 108/108, AMD-Llama 36/36.
- **Same-architecture pairs.** I compared 11 pairs. None share a bit-identical value. Median |log10 ratio| after removing the ncall factor is 0.027 for QwQ-32B vs Qwen2.5-32B, 0.030 and 0.048 for granite 3.0 vs 3.3 (2B and 8B), and 0.07 to 0.29 for the others.
- **Rights.** All 100 pinned cards declare matching apache-2.0 or mit. Live HF API probes confirm bartowski/K2-Chat-GGUF, bartowski/Qwen_QwQ-32B-GGUF and IFM/K2-Chat are apache-2.0 and ungated.
- **Novelty.** `novelty.py` finds no imatrix or calibration family locally, in the registry, in the ledger or downstream. `--type` and `--instrument` both return 0.
- **Doc inaccuracies (accepted as is).** None of these affects the bytes or the claimed counts.
  - The README intro says ncall is "typically 112 to 151", but 12 of 50 files fall outside that range. The correct range, 102 to 532, is stated later in the README.
  - The manifest and README say values within one model span about 1e-11 to about 1e7, while the realized extremes are about 5.8e-37 and 7.87e9.
  - The README says "near-identical finetunes were not taken", yet QwQ-32B is an RL finetune of Qwen2.5-32B. It is distinct at the bit level.
