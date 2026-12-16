# GitHub Copilot coding-agent LLM token accounting uint32 development

## Outcome

Accepted `azure_ghcp_agent_llm_prompt_tokens_u32` from the Azure Public Dataset release `ghcp-coding-agent-2026`.

It is the first corpus family of LLM-serving token accounting. Each value is the integer prompt (context) length, or the prompt-cache hit length, of one production GitHub Copilot coding-agent LLM call.

The publisher already appears in the corpus through `azure_vm2019_cpu_utilization_readings_f64` and `azure_aks_pod2026_lifetime_ms_u32`. Those measure VM CPU utilisation and pod lifetimes, which are different quantities, so this is a new source and a new quantity inside the existing service-telemetry modality. It is not a new modality.

## Source and rights

- **Source:** the GitHub release assets `date.2026-06-0{1..7}.tar.gz`, one per UTC date partition, 3,218,886,136 bytes in total.
  - Each asset is pinned by exact size and by the GitHub asset sha256.
  - All 7 digests were re-read from the release `expanded_assets` page and match.
- **License:** CC BY 4.0. The dataset page `GitHubCopilotCodingAgentDataset2026.md` says: *"The data is made available and licensed under a CC-BY Attribution License (https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE)."*
  - The repository LICENSE file is the CC BY 4.0 legal code.
  - Neither `DATASET_CARD.md` nor the analysis README adds any restriction.
- **Attribution:** Liu et al., *Agentic Coding in the Wild: Characterizing GitHub Copilot Traces at Production Scale*, arXiv:2608.00101.
- **Privacy:** the publisher states the release is metadata-only, with no code, prompts, responses, paths or user/account/org ids, and with hashed ids. The recipe emits only integer token counts.

## Shape and conversion

- **Upstream record:** one JSONL session, made of turns, each holding `llm_calls`.
- **Sample:** one published shard file `date=D/shard-NNNN.jsonl.gz`.
  - The dataset card documents "roughly 500 sessions per shard", and each day's `manifest.json` lists per-shard `n_sessions` and `size_bytes`.
  - Individual sessions (median about 10 calls) are far below the 1,000-value floor.
  - Shards are never split or merged, and session line order and call array order are preserved.
  - This follows the accepted same-publisher AKS pod-trace precedent (publisher CSV shards as samples) and the Borg and Azure VM trace-window precedents.
- **Decode:** `tarfile` streams each archive (`r|gz`, no extraction), each shard is gunzipped, and `json.loads` is applied per line. The build then walks turns → llm_calls and packs `tokens.prompt` and `tokens.cached` as `struct '<I'`. The two series are kept separate and call-aligned.
- **Missing values:**
  - Calls with prompt and cached both null (255,086, 2.74%, mostly UserCancel/Failure) are dropped from both series and counted.
  - Calls with cached alone null (174) are also dropped from both series and counted.
  - Fatal: prompt null with cached present (0 occurrences), bools, floats, strings, negatives and values ≥ 2^32.
- **Not emitted:** completion, total, cached_pct, durations, timestamps, model labels, message_metadata and tool batches.

## Accepted output

| series | samples | values | bytes | min / median / max values per sample | aggregate SHA-256 |
|---|---|---|---|---|---|
| `prompt_tokens_u32` | 606 | 9,054,995 | 36,219,980 | 2,927 / 14,911 / 21,028 | `679cee63c837471182c112e3de1f376093e961fa1c0928f245e631999391ec40` |
| `cached_prompt_tokens_u32` | 606 | 9,054,995 | 36,219,980 | 2,927 / 14,911 / 21,028 | `e48ce11fc3f524b6fed0e61264cc6fe794b0b7a4aac46c676bffd0b393a4932e` |

- **Totals:** 72,439,960 primary bytes from 301,026 sessions and 9,310,255 LLM calls.
- **Shards per day:** 112, 121, 121, 111, 96, 22 and 23.
- **Prompt:** max 1,001,234; 3,904,878 values (43.1%) exceed 65,535; median about 57k.
- **Cached:** max 989,132; 6.16% zeros; 18.5% equal to prompt (full hits); cached > prompt never occurs.
- **Strict v2: STRONG.**
  - prompt: best_bf 2.24 (zl.range_pack), nearest fdist 0.486 to zeolite powder XRD, gap -2.36%.
  - cached: best_bf 2.28 (zl.sparse_num), nearest fdist 0.461 to uniprot_mass_u32, gap -3.77%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0 and `verify_ok`.
  - It re-hashed all 7 archives while streaming them.
  - It re-derived every sample with the independent decoder and matched them byte-exact.
  - Its per-day anomaly counts equal the build's ingest stats (255,086 and 174 drops, 0 cached > prompt).
- **Local-only build:** `build.sh` reads only local archives. `download.sh` uses anonymous curl with resumable stall-based transfers and pinned size and sha256 checks. No credentials appear in any script.
- **Bytes:** I decoded all 1,212 sample files with `struct`.
  - Ranges and quantiles are as listed above, and no sample is duplicated.
  - I decoded raw `date=2026-06-07/shard-0000`: session 0 (prompt 5849 → 7031 → 7229…, cached 0, 0, 0, 7278…), the dropped all-null session 1, and session 2 starting at 20310 / 0. These match the first values of the `.bin` files exactly.
  - The values show genuine context ramps with cache-miss drops to 0 or to about 5k. They are not proxies, and the 32-bit width is honest because the upper bytes are used.
- **Rights:** I read the dataset-page license sentence and fetched the repo LICENSE ("Attribution 4.0 International"). The dataset card and README carry no added restrictions.
- **Novelty:**
  - `novelty.py --url` matches only other Azure releases (different quantities).
  - `--terms copilot agentic ContextTokens` gives no hits, and the llm/token hits are hidden states, tokenizer IDs and n-gram counts.
  - `--type` and `--instrument` give 0 matches; `--archive` gives only the AKS pod family.
  - A grep for other LLM-serving token traces (Azure LLM inference, BurstGPT, Splitwise) finds nothing.
- **Weak points:**
  - The sample unit is a publisher packaging shard of independent sessions, not a single acquisition. It is acceptable here because the shard is publisher-documented and has trace precedent.
  - Tokenizers differ across the 37 anonymized models. The quantity and generation process are still one billed context length.
  - The download-to-kept ratio is about 44×, but no leaner source exists and the kept signal is large.
