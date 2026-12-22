# bartowski llama.cpp legacy importance matrices (float32)

This recipe collects 50 llama.cpp **importance matrix** (`.imatrix`) files.
bartowski produced them with `llama-imatrix` while preparing imatrix-guided
GGUF quantizations, and committed each one to his Hugging Face `*-GGUF`
repository. Each file holds the calibration statistics of one complete run
over one dense decoder-only LLM. For every quantizable matmul weight tensor
it stores one float32 per input channel:

    value_j = (sum over calibration tokens of x_j^2 / count_j) * ncall

`x` is the activation that multiplies the tensor and `ncall` is the number of
512-token chunks processed. Typical values are 112 to 151, and every entry
of a file shares the same value. One sample is the concatenation of all
entry vectors of one file, in stored order, copied byte for byte.

## Why this material

- It is a native float32 artifact of a widely used tool: positive, heavy
  tailed and log-spread. Within one model, values run from about 1e-11 to
  about 1e7, and some outlier channels reach 2^24.
- It is not weights, quantization codes or scales, or hidden states, which
  are the existing ML families. It is an aggregate activation-energy
  statistic.

## Selection (pinned in `scripts/resources.tsv`)

The listing `https://huggingface.co/api/models?author=bartowski&full=true&cardData=true`
was fetched on 2026-12-21. It had 2,680 repositories. 923 of them carry an
imatrix file and have `cardData.license` set to `apache-2.0` or `mit`, and
538 of those carry a legacy `.imatrix` file.

From these, one repository was kept per distinct base model, with these rules:

- **Rights.** The bartowski card at the pinned commit must declare
  `license: apache-2.0|mit`. The upstream base-model card at a pinned commit
  must declare the **same** license. Repository tags were not trusted.
  Finetunes of Llama bases tagged apache-2.0 were excluded, and so were
  Qwen2.5-3B and Qwen2.5-72B (Qwen license), deepseek-coder (DeepSeek
  license) and Falcon.
- **Dense only.** All MoE models were excluded: OLMoE, Qwen3-30B-A3B,
  Phi-3.5-MoE, granite a400m/a800m and Mixtral. Their expert tensors use a
  stacked per-expert layout. The parser also rejects any `*_exps` or
  `ffn_gate_inp` entry. RWKV was excluded as non-transformer.
- **Legacy format only.** Every file was created between 2024-05 and
  2025-07. The parser rejects `GGUF` magic and any file whose entry walk
  does not end exactly at the trailer.

The 50 samples cover 7 MIT and 43 Apache-2.0 repositories. Several samples
share an architecture but have different weights, which gives different
statistics. For example, Qwen2.5-7B-Instruct, Qwen2.5-Coder-7B,
Qwen2.5-Math-7B and Qwen2-7B all share the Qwen2 7B layout. Near-identical
finetunes of one base were not taken.

## Native duplication (documented, not removed)

llama-imatrix records the input-activation statistic once per weight
tensor. Tensors that consume the same input therefore carry **identical**
vectors: `attn_q`, `attn_k` and `attn_v` share one, and `ffn_gate` and
`ffn_up` share another. These vectors appear as exact repeated blocks in
the stored file. They are native file content and are emitted unchanged, so
about 25-30% of values in a sample are repeats. Stored entry order is
llama.cpp's `std::unordered_map` iteration order, not layer order. It is
preserved as is. The per-sample TSV under
`filtered/<id>/entries/<sample>.tsv` maps value offsets to entry names.

## Missing values

None are expected. NaN, ±Inf, negative values or -0.0 invalidate the whole
file. download.sh, build.sh and verify.sh all check for them. Exact zeros,
from channels that were never active, are preserved and counted in
`samples.jsonl`.

## Output

- `samples/<id>/imatrix_activation_sumsq_f32/<sample_id>.bin`: raw
  little-endian float32, one file per model.
- `index/<id>/samples.jsonl` has one row per sample, with these fields:
  - the required index fields
  - SHA-256, min/max (computed from the stored float32), zero count and
    distinct count
  - `n_entries`, `ncall_min`/`ncall_max`, `last_call` and the calibration
    file name
  - source repo, revision and SHA-256
  - license, base model and base-model revision
- Auxiliary, not a series: the per-sample entry tables (name, ncall, nval,
  offset) and `filtered/<id>/build_stats.json`.

Expected download: 307,927,473 B of imatrix files plus 1,208,093 B of model
cards (realized: 309,174,238 B under `.data/*/<id>` including logs).

Realized primary output (build of 2026-12-21): 50 samples, 76,877,824
float32 values, 307,511,296 bytes. The smallest sample is AMD-Llama-135m at
79,872 values, the largest K2-Chat at 5,693,440, and the median is 1,327,104.
Distinct/total value ratio per sample ranges from 0.64 to 0.995 (the low end
is the q/k/v and gate/up repetition; Poro-34B's fused QKV gives the high
end). Exact zeros: 2,083 values in total (2,002 in granite-34b-code-instruct, 74 in
granite-20b-code-instruct, 3 in moxin-llm-7b, 4 in Poro-34B-chat); no entry
is all-zero. ncall ranges from 102 to 532 chunks per model.

Calibration text (from each file's trailer) is bartowski's
`calibration_datav3.txt` for 45 files, `calibration_data.txt` for 2 and
`groups_merged.txt` for 3 older Yi-1.5 files. It is recorded per sample in
`samples.jsonl`.

```bash
bash staging/hf_bartowski_llamacpp_imatrix_activation_sumsq_f32/download.sh
bash staging/hf_bartowski_llamacpp_imatrix_activation_sumsq_f32/build.sh
bash staging/hf_bartowski_llamacpp_imatrix_activation_sumsq_f32/verify.sh
```

Logs are written to `.data/logs/hf_bartowski_llamacpp_imatrix_activation_sumsq_f32/`.

## Samples

| # | Sample (bartowski repo) | Base model | License | imatrix bytes |
|---|---|---|---|---|
| 1 | Qwen2.5-0.5B-Instruct | Qwen/Qwen2.5-0.5B-Instruct | apache-2.0 | 988,610 |
| 2 | Qwen2.5-1.5B-Instruct | Qwen/Qwen2.5-1.5B-Instruct | apache-2.0 | 2,042,214 |
| 3 | Qwen2.5-7B-Instruct | Qwen/Qwen2.5-7B-Instruct | apache-2.0 | 4,536,678 |
| 4 | Qwen2.5-14B-Instruct | Qwen/Qwen2.5-14B-Instruct | apache-2.0 | 8,563,610 |
| 5 | Qwen2.5-32B-Instruct | Qwen/Qwen2.5-32B-Instruct | apache-2.0 | 14,957,098 |
| 6 | Qwen2-0.5B-Instruct | Qwen/Qwen2-0.5B-Instruct | apache-2.0 | 988,611 |
| 7 | Qwen2-7B-Instruct | Qwen/Qwen2-7B-Instruct | apache-2.0 | 4,536,679 |
| 8 | Qwen2.5-Coder-7B-Instruct | Qwen/Qwen2.5-Coder-7B-Instruct | apache-2.0 | 4,536,678 |
| 9 | Qwen2.5-Math-7B-Instruct | Qwen/Qwen2.5-Math-7B-Instruct | apache-2.0 | 4,536,678 |
| 10 | Qwen_QwQ-32B | Qwen/QwQ-32B | apache-2.0 | 14,957,098 |
| 11 | Qwen_Qwen3-8B | Qwen/Qwen3-8B | apache-2.0 | 5,316,782 |
| 12 | Qwen_Qwen3-32B | Qwen/Qwen3-32B | apache-2.0 | 15,219,242 |
| 13 | OLMo-2-1124-7B-Instruct | allenai/OLMo-2-1124-7B-Instruct | apache-2.0 | 4,562,186 |
| 14 | OLMo-2-1124-13B-Instruct | allenai/OLMo-2-1124-13B-Instruct | apache-2.0 | 7,136,338 |
| 15 | Phi-3.1-mini-4k-instruct | microsoft/Phi-3-mini-4k-instruct | mit | 2,232,616 |
| 16 | Phi-3-medium-4k-instruct | microsoft/Phi-3-medium-4k-instruct | mit | 5,330,288 |
| 17 | Phi-3.5-mini-instruct | microsoft/Phi-3.5-mini-instruct | mit | 2,232,616 |
| 18 | phi-4 | microsoft/phi-4 | mit | 5,330,288 |
| 19 | microsoft_Phi-4-mini-reasoning | microsoft/Phi-4-mini-reasoning | mit | 2,232,616 |
| 20 | Mistral-7B-Instruct-v0.3 | mistralai/Mistral-7B-Instruct-v0.3 | apache-2.0 | 4,988,169 |
| 21 | Mistral-Nemo-Instruct-2407 | mistralai/Mistral-Nemo-Instruct-2407 | apache-2.0 | 7,054,418 |
| 22 | Mistral-Small-24B-Instruct-2501 | mistralai/Mistral-Small-24B-Instruct-2501 | apache-2.0 | 10,003,538 |
| 23 | mathstral-7B-v0.1 | mistralai/Mathstral-7B-v0.1 | apache-2.0 | 4,988,170 |
| 24 | granite-3.0-2b-instruct | ibm-granite/granite-3.0-2b-instruct | apache-2.0 | 3,286,098 |
| 25 | granite-3.0-8b-instruct | ibm-granite/granite-3.0-8b-instruct | apache-2.0 | 5,989,458 |
| 26 | ibm-granite_granite-3.3-2b-instruct | ibm-granite/granite-3.3-2b-instruct | apache-2.0 | 3,286,098 |
| 27 | ibm-granite_granite-3.3-8b-instruct | ibm-granite/granite-3.3-8b-instruct | apache-2.0 | 5,989,458 |
| 28 | granite-20b-code-instruct | ibm-granite/granite-20b-code-instruct-8k | apache-2.0 | 8,952,796 |
| 29 | granite-34b-code-instruct | ibm-granite/granite-34b-code-instruct-8k | apache-2.0 | 15,150,879 |
| 30 | SmolLM2-135M-Instruct | HuggingFaceTB/SmolLM2-135M-Instruct | apache-2.0 | 606,008 |
| 31 | SmolLM2-360M-Instruct | HuggingFaceTB/SmolLM2-360M-Instruct | apache-2.0 | 1,072,394 |
| 32 | SmolLM2-1.7B-Instruct | HuggingFaceTB/SmolLM2-1.7B-Instruct | apache-2.0 | 1,971,650 |
| 33 | HuggingFaceTB_SmolLM3-3B | HuggingFaceTB/SmolLM3-3B | apache-2.0 | 3,362,990 |
| 34 | Yi-1.5-6B-Chat | 01-ai/Yi-1.5-6B-Chat | apache-2.0 | 4,562,182 |
| 35 | Yi-1.5-9B-Chat | 01-ai/Yi-1.5-9B-Chat | apache-2.0 | 6,843,286 |
| 36 | Yi-1.5-34B-Chat | 01-ai/Yi-1.5-34B-Chat | apache-2.0 | 15,251,074 |
| 37 | Yi-Coder-9B-Chat | 01-ai/Yi-Coder-9B-Chat | apache-2.0 | 6,843,290 |
| 38 | internlm3-8b-instruct | internlm/internlm3-8b-instruct | apache-2.0 | 6,695,834 |
| 39 | THUDM_GLM-4-9B-0414 | zai-org/GLM-4-9B-0414 | mit | 5,476,108 |
| 40 | THUDM_GLM-4-32B-0414 | zai-org/GLM-4-32B-0414 | mit | 13,129,567 |
| 41 | h2o-danube3-4b-chat | h2oai/h2o-danube3-4b-chat | apache-2.0 | 3,200,450 |
| 42 | h2o-danube3-500m-chat | h2oai/h2o-danube3-500m-chat | apache-2.0 | 855,674 |
| 43 | AMD-OLMo-1B | amd/AMD-OLMo-1B | apache-2.0 | 1,314,426 |
| 44 | AMD-Llama-135m | amd/AMD-Llama-135m | apache-2.0 | 322,262 |
| 45 | baidu_ERNIE-4.5-0.3B-PT | baidu/ERNIE-4.5-0.3B-PT | apache-2.0 | 741,452 |
| 46 | moxin-llm-7b | moxin-org/Moxin-7B-LLM | apache-2.0 | 5,611,694 |
| 47 | INTELLECT-1-Instruct | PrimeIntellect/INTELLECT-1-Instruct | apache-2.0 | 6,546,980 |
| 48 | RekaAI_reka-flash-3 | RekaAI/reka-flash-3 | apache-2.0 | 9,956,342 |
| 49 | Poro-34B-chat | LumiOpen/Poro-34B-chat | apache-2.0 | 10,845,423 |
| 50 | K2-Chat | IFM/K2-Chat | apache-2.0 | 22,792,379 |
