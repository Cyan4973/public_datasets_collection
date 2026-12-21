# GLM-4.7-FP8 DistillKit top-128 log-probabilities bfloat16 development

## Outcome

Accepted `hf_glm47_distillkit_top128_logprobs_bf16`: the per-token top-128 next-token log-probabilities of the zai-org/GLM-4.7-FP8 teacher (358B MoE). They come from the Hugging Face dataset `JackBinary/GLM-4.7-358B-logits`, pinned at revision `d8745d8b080f5737bfd27cb0eabaf9c5259fd148`.

No local or downstream family holds LLM output distributions. The nearest local kinds are:
- `llm_hidden_state` (bf16/f16 residual-stream activations)
- `lczero_test80_selfplay_mcts_policy_f32` (MCTS move probabilities)

This recipe adds a new quantity within neural-network inference outputs: sorted, monotone top-k log-probability ramps on the coarse bf16 lattice. Strict v2 rated it STRONG (best_bf 6.19 via `zl.delta_int`, transformer gap -0.72%, nearest fdist 0.636).

## Source and rights

- Source: `https://huggingface.co/datasets/JackBinary/GLM-4.7-358B-logits` (227 files, 225 `data_N.parquet` shards, ~53.8 GB, last modified 2026-01-30)
- Files used:
  - `data_0.parquet`: 243,106,748 B, LFS sha256 `21378da9…2140`
  - `data_100.parquet`: 232,600,514 B, LFS sha256 `0cab73ab…4468`
- Fetched ranges:
  - footer, 1,415 B per file, SHA-256 pinned
  - bytes `[0, end of compressed_logprobs)`, SHA-256 pinned: data_0 `96966076…ee40` (75,450,431 B), data_100 `cde38b2f…da63` (72,104,711 B)
- Download total: 147,559,441 bytes. The `bytepacked_indices` token-id chunks (~160 MB per file) are never fetched.
- License: MIT. The SHA-pinned dataset card front matter says `license: mit`, and the HF API reports `cardData.license = mit`, not gated. The teacher model zai-org/GLM-4.7-FP8 is also MIT. The extraction tool, arcee-ai DistillKit, is Apache-2.0.
- Only numeric model outputs are collected. The prompt texts (fineweb-100k_en-med, python-codes-25k, multilingual-text) and the token ids are not emitted.

## Shape and conversion

`compression_config.yaml` (pinned) reads `exact_dtype: bfloat16, exact_k: 128, k: 128, delta_encoding: false, polynomial_terms: [], residual_bins: []`. DistillKit's `compress_monotonic_logprobs` therefore writes `logprobs[..., :128].to(bfloat16).view(uint8)`: each position's 256-byte inner list of the `compressed_logprobs` `list<list<uint8>>` column is exactly 128 little-endian bf16 log-probabilities, in descending order.

The pure-stdlib decoder (`scripts/glmpq.py`):
- handles Thrift compact, snappy, RLE/bit-packed hybrid levels and indices, the PLAIN INT32 dictionary mapped to bytes, and DATA_PAGE v1/v2
- walks every page and requires def level 5 everywhere and inner lists of exactly 256 values
- splits rows on rep level 0

Build requires positions per row to equal `len(input_ids) - 1`. Each natural record is one Parquet row (one prompt sequence), emitted verbatim as a `positions × 128` position-major bf16 matrix. There is no conversion, re-ordering or de-interleaving.

## Accepted output

- Series: `glm47_fp8_top128_next_token_logprobs_bf16` (primary, native_numeric, float16 `float_format = "bfloat16"`, little-endian)
- Samples: 2,000 (1,000 rows from each file)
- Primary values: 145,395,200
- Primary bytes: 290,790,400
- Positions: 1,135,900 (data_0 580,347; data_100 555,553)
- Sample size: minimum 1,024 values (8 positions), median 71,168 values (556 positions), maximum 130,944 values (1,023 positions, the source's 1,024-token cap, reached by 533 rows)
- Value range: -45.25 to 0.0. 0 positive, 0 non-finite, 2,287 exact 0.0 values.
- Distinct bf16 words: 2,870
- Rank-order violations: 0 (every position is non-increasing)
- Duplicate rows: 0

## Judge checks

- `python3 tools/autocollect/gate.py staging/hf_glm47_distillkit_top128_logprobs_bf16`: PASS, no warnings.
- `bash staging/hf_glm47_distillkit_top128_logprobs_bf16/verify.sh`: verify_ok. Both range SHA-256s are enforced (pinned=yes); every row is re-decoded and its hash matches; a float-rank recomputation gives 0 violations; manifest totals match.
- build.sh reads only `.data/downloads`, with no network calls. No credentials appear in any script. The download scripts predate the download run; `resources.json` was changed afterwards only to add the range SHA pins.
- Byte inspection of 12 random samples, decoded with struct in `/tmp/autocollect/…`:
  - Read as bf16, per-position top-128 probability mass has median 0.996–1.000 and max ≤1.011. Read as IEEE f16, the mass would be 9–12, which is impossible, so `bfloat16` is confirmed.
  - Position 0 is a flat distribution (top-1 ≈ -8.6, mass ≈ 0.0075). Later positions are peaked (median top-1 -0.01 to -0.7).
- Whole-series duplicate scan: 569 of 1,135,900 position blocks (0.05%) repeat, at most 19 times. No shared 8-position prefixes.
- DistillKit source (`monotonic_logprobs.py`) confirms the exact-values-first bf16 `.view(uint8)` layout. The HF API confirms MIT, not gated, sha `d8745d8b`; the teacher is MIT.
- Novelty: novelty.py was run through a /tmp wrapper, because `normalize_url` raises on a bracketed URL in an existing manifest. The URL, term, type, instrument and archive searches find nothing beyond the candidate itself. Labelled `new_quantity`, not `new_modality`, because hidden states and the lczero MCTS policy distribution are comparable neural-network inference outputs.
