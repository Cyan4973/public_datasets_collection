# Azure LLM Inference Trace 2024 per-request token counts uint16 development

## Outcome

Accepted `azure_llm2024_inference_generated_tokens_u16`. It holds the per-request output and context token counts of two production Azure LLM inference services (code completion and conversation). They come from the Microsoft Azure Public Dataset "Azure LLM inference trace 2024", the data of DynamoLLM (HPCA 2025).

This family is distinct from the accepted `azure_ghcp_agent_llm_prompt_tokens_u32`. That recipe keeps session-ramped agentic prompt and cached-prompt context lengths, 32 bits wide, from the 2026 GitHub Copilot coding-agent traces. This recipe keeps independent, non-agentic inference requests with their generated (output) token counts. Those counts are a quantity absent from the corpus at any width. The recipe also keeps the bounded (≤ ~8k) context counts at 16 bits.

## Source and rights

- Source: GitHub release `dataset-llm-2024` of `Azure/AzurePublicDataset`
  - `AzureLLMInferenceTrace_code_1week.csv`: 691,989,454 bytes, sha256 `71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f`
  - `AzureLLMInferenceTrace_conv_1week.csv`: 1,135,195,393 bytes, sha256 `a0cc9b969a9bbf0fd811802cbf4323edd3a209ace791e3799ad4f9207f213941`
- License: CC BY 4.0. The dataset page `AzureLLMInferenceDataset2024.md` (sha256 `b4018009…`, identical to the live page on 2026-12-19) says: "The data is made available and licensed under a CC-BY Attribution License". The same page links both CSV assets. The repository `LICENSE` is the CC BY 4.0 legal code (18,653 bytes, sha256 `9bbc1ea9…`).
- Citation: Stojkovic, Zhang, Goiri, Torrellas, Choukse, "DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency", HPCA 2025.
- Safety: the trace holds only a timestamp and two token counts per request. The publisher states that prompt content is not visible.

## Shape and conversion

Each release file is one continuous week of request log for one service, with header `TIMESTAMP,ContextTokens,GeneratedTokens`. Every row is parsed and the timestamp is converted to UTC to assign the day. Each count is stored unchanged as a little-endian uint16, in file order; file order is timestamp order (0 decreases). One sample is one service × UTC day, following the precedent of `azure_functions_blob2020_blob_bytes_u32` (region × UTC day). The two quantities and the two services are four separate series and are never interleaved. Timestamps are not emitted. The build fails on a bad header or field count, a non-integer or >65535 count, a row outside the 7-day window, or a missing day.

## Accepted output

| series | samples | values | bytes |
|--|--|--|--|
| `generated_tokens_code_u16` | 7 (2024-05-10..16) | 16,803,695 | 33,607,390 |
| `generated_tokens_conv_u16` | 7 (2024-05-12..18) | 27,303,999 | 54,607,998 |
| `context_tokens_code_u16` | 7 | 16,803,695 | 33,607,390 |
| `context_tokens_conv_u16` | 7 | 27,303,999 | 54,607,998 |

- Primary samples: 28
- Primary values: 88,215,388
- Primary bytes: 176,430,776
- Minimum sample: 929,659 values (code, Sunday 2024-05-12)
- Median sample: 3,133,016.5 values
- Maximum sample: 4,778,612 values (conv, 2024-05-14)
- Zero values: 0. Timestamp decreases: 0.

Value ranges:
- GeneratedTokens/code: 1..5000, median 8-9.
- GeneratedTokens/conv: 1..1200, with 1500 on two days; median 40-43.
- ContextTokens/code: 1..7692 (7743 once), with a pile-up at 7686.
- ContextTokens/conv: 1..7999.

Strict v2 verdict is OK:

| series | nearest family | fdist | best_bf |
|--|--|--|--|
| gen/code | FAIR-MAST RGB camera | 0.21 | 3.00 |
| gen/conv | census PUMS person weight | 0.28 | 2.09 |
| ctx/code | LCLS VISAR streak | 0.31 | 1.30 |
| ctx/conv | LCLS VISAR streak | 0.26 | 1.37 |

There are no redundant series, no sibling clones, and no fill or interleave warnings.

## Judge checks

- `gate.py` passes with no warnings. I ran `verify.sh` myself and it exited 0 (82 s); its independent parser gave byte equality, matching index stats and the manifest totals.
- `build.sh` reads only the two sha256-checked local CSVs. The scripts contain no credentials.
- Bytes, checked with `struct`:
  - The first 15 GeneratedTokens and ContextTokens values of code 2024-05-10 equal the first 15 CSV rows.
  - Percentiles, entropy (5.3 / 7.6 / 12.2 / 11.6 bits) and zlib ratios (2.25x / 1.65x / 1.15x / 1.18x) are stable across days within each series.
  - No 6-gram of (ctx, gen) pairs is shared across days (0/458,683 code and 0/630,919 conv probes) or between the halves of a day. There are 474k-1.19M distinct pairs per day, so these are real records rather than replayed or resampled traffic.
  - Each day starts and ends within 0.1 s of midnight.
- Rights: I read the downloaded page and LICENSE and confirmed the live page is byte-identical to the pinned copy. The license sentence covers "the data", and the page links both exact CSV assets.
- Novelty:
  - `novelty.py --terms` has no hits outside this candidate. `--url` crashes on a malformed corpus URL, so I grepped by hand: no manifest uses release `dataset-llm-2024`.
  - Measurement type and instrument line are absent from the vocabulary.
  - The downstream 16-bit corpus holds no LLM request-trace family; its `tokens_*` families are tokenizer IDs.
  - Labelled `new_source`, not `new_modality`, because LLM token accounting already exists at 32 bits (GHCP).
- Proxy concern: token counts here are the workload-size quantity the trace was published for (the paper replays input and output sizes), not catalog text-length metadata. This matches the GHCP acceptance and the accepted request-size families (block I/O size, blob bytes).
- ContextTokens is near-incompressible, but it is a genuine, distinct measured quantity that Strict v2 scores as novel, so it stays primary.
- Sample count is 7 per series, which is the full released population. Hourly or fixed-size splits would be sharding.
