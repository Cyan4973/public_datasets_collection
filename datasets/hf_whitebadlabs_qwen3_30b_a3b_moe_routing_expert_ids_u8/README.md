# Qwen3-30B-A3B MoE router top-8 expert selections (uint8)

Source: [whitebadlabs/moe-routing-traces](https://huggingface.co/datasets/whitebadlabs/moe-routing-traces)
on Hugging Face, subset `qwen3moe`, files `qwen3moe_v1.npz` + `qwen3moe_v1.json`, pinned to
revision `7dd8d9cca234d89d4a39fe714855a04beff48477`. License CC-BY-4.0 (card YAML
`license: cc-by-4.0`; "CC-BY-4.0 for the traces (our measurements)"). Qwen3-30B-A3B itself is Apache-2.0.

## What the numbers are

Qwen3-30B-A3B has 48 transformer layers, each with a mixture-of-experts feed-forward block of
128 routed experts. For every token, a learned linear router per layer scores the 128 experts and
the top 8 are executed. Whitebad Labs captured these decisions in vLLM 0.33.0 (BF16 weights, greedy
decoding, seed 0, at most 256 new tokens, batch 1, prefix caching on) for 1,200 prompts: 400 GSM8K
test math problems, 400 WildChat-1M chat turns and 400 github-code-clean snippets (Java/Python/JS).
No prompt text or token ids are published, only expert indices.

Each value is one selected expert index (0..127). Layout per request: `[routed_tokens, 48, 8]`,
token-major, then MoE layer 0..47, then pick 0..7 in the router's selection order (upstream does not
sort them; within each group the 8 indices are distinct).

## Natural record and scope

One sample = one inference request: its `ids_<r>_prefill` rows (one per prompt token), then its
`ids_<r>_decode` rows (one per generated token except the last, which is never fed back). Requests
are never concatenated. All 1,200 requests are emitted (`req_0000.bin` .. `req_1199.bin`).

| quantity | value |
|---|---|
| samples | 1,200 |
| routed tokens | 342,464 prefill + 257,518 decode = 599,982 |
| values / bytes | 230,393,088 |
| sample size | min 23,040 / median 129,408 / max 900,480 values (60 / 337 / 2,345 tokens) |

13 code requests stopped after one generated token; upstream has no decode member for them, so
their sample is prefill only. The json `routed_rows` per request equals prefill + decode rows for
all 1,200 requests, and also equals `prompt_tokens + completion_tokens - 1`. In this capture
prefix caching never dropped prompt rows.

Per-request `domain` (math/chat/code), `split` (calib/holdout), `prompt_id` and token counts are
copied into `samples.jsonl` as metadata only. They are not series.

## Conversion

The npz is a ZIP whose 2,387 members are all STORED (zip64 extras, as written by `numpy.savez`).
`scripts/moe_routing.py build` opens it with `zipfile`, parses each NPY v1 header (magic,
u16 length, `ast.literal_eval`), and requires `descr '<u2'`, `fortran_order False`, shape
`(rows, 48, 8)`. It decodes with `array('H')` (byteswapped on big-endian hosts), asserts every
value is below 128 and that the 8 picks of every (token, layer) are distinct, then narrows to uint8.
The narrowing is lossless: upstream stores the ids as uint16, but 128 experts need only 7 bits,
so u8 is the honest width.

`verify.sh` re-derives every sample independently. It uses its own ZIP / zip64 central-directory
reader with a CRC-32 check per member, an exact NPY header string match and `struct` little-endian
unpacking, then compares bytes with each emitted file. It also checks index fields, the
0..127 alphabet, distinct picks, the absence of duplicate samples, totals, and manifest counts.

## Why this is a numeric target and not "opaque IDs"

The expert index is the model's own discrete decision. It is not a database key or row label.
Expert `e` of layer `l` is a fixed set of weights with a stable specialization. The same index
recurs whenever the router sends similar hidden states to it, so the stream has persistent
per-layer state semantics. The corpus already accepts 8-bit categorical state codes with the same
character: ENCODE ChromHMM chromatin states (`encode_roadmap_chromhmm18_state_bins_u8`), DWD
present-weather `ww` codes, MRMS PrecipFlag, ESA WorldCover land-cover classes and Sentinel-2 scene
classification. The structure is real and model-generated:
- the alphabet is imbalanced (router load: top expert about 1.4% of picks, rarest about 0.4%, H0 about 6.95 of 7 bits);
- consecutive tokens share experts in the same layer: on the probe prefix, a token's top-8 set in a
  layer shares 3.11 experts on average with the previous token's set in that layer (random
  expectation 0.5). These repeats sit at lag 384 values;
- each layer has its own expert-popularity profile (period-8 / period-384 structure);
- picks are emitted in score order, so pick position 0 is the highest-scoring expert.

On a 2 MB prefix probe (21 members, 1,017,216 values) H0 was 6.946 bits/value, zlib -9 gave
ratio 0.856 and xz -9e gave 0.741. An order-0 coder would reach about H0/8 = 0.868, so the
higher-order structure is substantial. After the full build, a seeded random draw of 40 built samples
(7,448,064 values) gave pooled H0 6.983 bits, zlib -9 ratio 0.834, xz -9e ratio 0.750, and an
average of 3.50 of 8 experts repeated from the previous token in the same layer. This kind of data is what expert caching, prefetching and
load-balancing research models (the producer's HeteroFlash project).

## Novelty and homogeneity

No local recipe, registry entry or ledger row covers runtime MoE routing decisions. The nearest
MoE-related families are weight codes and scales (gpt-oss E2M1 codes, E8M0 / NVFP4 scales,
DeepSeek FP8 codes). Those are static parameters, not per-token decisions. Near-uniform 8-bit ID
streams (detector ids, log event ids) are memoryless and come from different processes.

One model, one engine configuration, one alphabet and one series. Prompt domain only changes which
experts are hot. The repository's other subsets (gpt-oss-120b top-4/128, DeepSeek-V2-Lite top-6/64,
Qwen3.6 top-8/256, GLM-5.3-Flash top-8/288, which exceeds u8, and DeepSeek-V4-Pro) are different
models and regimes, and are not downloaded.

## Caveats

- Small-lab provenance (Whitebad Labs, posted 2026-12). The revision, sizes and SHA-256 are pinned.
- Short greedy generations at batch 1. Sampled or long-context routing may differ (upstream limitation).
- Download 461.7 MB for 230.4 MB of output. The 2x ratio comes from the uint16 storage, and no leaner source exists.

## Files

- `download.sh`: fetches README.md, json and npz at the pinned revision (resumable curl). It checks
  sizes and SHA-256, then `moe_routing.py validate` checks the license text, the json metadata and
  the ZIP structure.
- `build.sh`: runs the parser selftest (synthetic npz with zip64 STORED members, missing decode
  member, negative tests), then builds the samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation, described above.
