# GLM-4.7-FP8 teacher top-128 next-token log-probabilities (DistillKit, bfloat16)

Teacher-model output distributions from the Hugging Face dataset
[JackBinary/GLM-4.7-358B-logits](https://huggingface.co/datasets/JackBinary/GLM-4.7-358B-logits)
(MIT), pinned at revision `d8745d8b080f5737bfd27cb0eabaf9c5259fd148`. The author
ran [zai-org/GLM-4.7-FP8](https://huggingface.co/zai-org/GLM-4.7-FP8) (358B MoE,
MIT) over prompts from fineweb, python-codes-25k and multilingual-text with
[arcee-ai DistillKit](https://github.com/arcee-ai/DistillKit), and stored at
every token position the 128 most likely next tokens:

- `bytepacked_indices`: token ids (not collected)
- `compressed_logprobs`: their log-probabilities. With this repository's
  `compression_config.yaml` (`exact_dtype: bfloat16`, `exact_k: 128`, `k: 128`,
  `delta_encoding: false`, no polynomial or residual terms), DistillKit's
  `compress_monotonic_logprobs` writes `logprobs[..., :128].to(bfloat16).view(uint8)`.
  Each position is therefore exactly 256 bytes: 128 little-endian bf16 values,
  sorted in descending order (rank 1 first), all <= 0, in nats.

Only the model's numeric outputs are kept. Prompt texts and token ids are never
emitted. Of the small `input_ids` chunk, only the list lengths are read, to
cross-check that each row has positions = len(input_ids) - 1.

## Scope

Two whole Parquet files spread across the 225 shards: `data_0.parquet` and
`data_100.parquet`, 1000 rows each, giving 2,000 samples. One sample is one
Parquet row (one prompt sequence): a `positions x 128` bf16 matrix, position-major,
little-endian, copied verbatim. Positions per row range from 8 to 1023 in data_0
(about 580 on average). Expected output is 145,395,200 values = 290,790,400 bytes in
one primary series, `glm47_fp8_top128_next_token_logprobs_bf16`. No other
DistillKit dataset or config is mixed in: arcee's own packed sets use
polynomial or quantized residual configs, which is a different regime.

## Download (about 147.6 MB)

`download.sh` never fetches whole files. For each file it:

1. checks `x-repo-commit`, `x-linked-size` and `x-linked-etag` (LFS sha256)
   from a HEAD request on the pinned `resolve` URL
2. range-fetches the 1,415-byte footer and checks its SHA-256 and every pinned
   fact (num_rows, schema levels, column offsets, sizes, codec, num_values)
3. range-fetches bytes `[0, end of compressed_logprobs chunk)`: PAR1 magic,
   the `input_ids` chunk (~1.2 MB), then the `compressed_logprobs` chunk
   (~71-74 MB). The 160+ MB `bytepacked_indices` chunk is skipped.
   Transfers resume: each attempt's bytes are appended only after the final
   response is verified to be the exact `206` with the expected Content-Range.
   Transfers are bounded by speed limits (`--speed-limit 1024 --speed-time 120`),
   not by `--max-time`.
4. walks every page header of both chunks: pages must tile each chunk exactly
   and their num_values must sum to the footer's. The range SHA-256 is written to
   `<range>.sha256` and must equal the value pinned in `scripts/resources.json`
   (data_0 `9696607673713e95...`, data_100 `cde38b2fc40023cd...`).

The dataset card (license evidence: front matter `license: mit`) and
`compression_config.yaml` are fetched by SHA-256 and checked semantically.

## Build

`scripts/glmpq.py` is a pure-stdlib Parquet reader derived from the accepted
`hf_jat_babyai_bosslevel_symbolic_object_grid_u8` reader: Thrift compact,
snappy, RLE/bit-packed hybrid (bit-packed tail padding truncated to page
num_values), PLAIN INT32 dictionary mapped to bytes, and DATA_PAGE v1 (v2 also
supported). It walks every page of the chunk, requires def level 5 for every
entry (no null or empty list at any level), and requires every inner list to
start exactly every 256 entries (rep level <= 1). It splits rows on rep level 0.
`scripts/selftest_glmpq.py` exercises all of this, plus six rejection cases, on
synthetic chunks built by an independent writer. It runs before download and
build.

Build fails on any non-finite value, positions != len(input_ids) - 1, a constant
row, or realized rows and values that disagree with the footer. Values > 0 are
counted and tolerated only up to a 1e-6 fraction (none expected; log-probs are
<= 0). Rank-order violations inside a position are counted and reported, not
fixed. A probe of the first 39 rows of data_0 found none.

## Verify

`verify.sh` re-decodes every row from the downloads and byte-compares it with
the build's SHA-256. It then recomputes from the sample files, using a float rank
mapping (build uses uint16 word order): finiteness, sign, exact min and max from
the stored bf16 words, and per-position rank-order violations, which must match
the index. It requires >= 99.9 % non-increasing steps (a misaligned decode gives
about 50 %), >= 1000 distinct words, <= 1 % duplicate rows, the repository
floors, and the manifest totals.

## Realized output (build of 2026-12-21)

- 2,000 samples, 145,395,200 bf16 values, 290,790,400 bytes; median sample
  71,168 values (556 positions).
- data_0: 580,347 positions, values -45.25 to 0.0; data_100: 555,553 positions,
  values -43.0 to 0.0. 0 positive values, 0 non-finite values.
- 0 rank-order violations: every position is non-increasing across its 128
  ranks (the screener's ~99.9998 % estimate was conservative).
- 2,870 distinct bf16 words across the whole series.

## Probe facts

- data_0: 1 row group, 1000 rows. compressed_logprobs is SNAPPY with a 256-entry
  dictionary page and v1 data pages of about 1M values; rows span page
  boundaries.
- Probe of the first 5 pages: 10 M values/s decode, positions per row equal to
  len(input_ids) - 1 for every complete row, values -34.5 to 0.0, and 0
  rank-order violations.
- Position 0 of each row (prefix = the first token only) is a flat, high-entropy
  distribution (top-1 near -8.7). Later positions are peaked, with top-1
  near 0.
