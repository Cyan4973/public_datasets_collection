# GitHub Copilot Coding Agent Traces 2026 (Azure Public Dataset, CC BY 4.0): Per-LLM-Call Prompt Token Count and Cached Prompt Token Count in Session Order (9.3M calls, 301K agentic sessions, June 1-7 2026), UInt32

- Candidate id: `azure_ghcp_agent_llm_prompt_tokens_u32`
- Width: uint32
- Quantity: Integer token counts per agent LLM call: tokens.prompt (full context length sent to the model) and tokens.cached (prompt-cache hit tokens). Shown in session/turn/call order, so each session is a growing context ramp (about 5k to 200k+ tokens) with cache-miss drops to 0 or to the system-prompt size.
- Source: https://github.com/Azure/AzurePublicDataset/blob/master/GitHubCopilotCodingAgentDataset2026.md
- Resources: https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-01.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-02.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-03.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-04.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-05.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-06.tar.gz, https://github.com/Azure/AzurePublicDataset/releases/download/ghcp-coding-agent-2026/date.2026-06-07.tar.gz, https://raw.githubusercontent.com/Azure/AzurePublicDataset/master/analysis/GitHubCopilotCodingAgents/schema.json
- License: CC-BY-4.0
- License evidence: https://github.com/Azure/AzurePublicDataset/blob/master/GitHubCopilotCodingAgentDataset2026.md
- License quote: The data is made available and licensed under a CC-BY Attribution License (https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE). By downloading it or using them, you agree to the terms of this license.
- Natural record: One sample = one trace shard (date=YYYY-MM-DD/shard-NNNN.jsonl.gz, about 5.4 MB gz each, about 24 per small day and about 570 in total). Each shard holds whole sessions. Per session, walk turns then llm_calls in order and emit tokens.prompt to series 1 and tokens.cached to series 2.
- Estimated samples: 570
- Estimated primary values: 18,600,000
- Estimated download bytes: 3,070,000,000
- Estimated primary bytes: 74,400,000
- Decode path: tarfile (stdlib) streams the .tar.gz members. gzip + json.loads per JSONL line, then iterate record['turns'][*]['llm_calls'][*]['tokens'] ints and struct.pack('<I'). Prompt token values above 65535 are common (mean about 68k from 631.4B / 9.3M); range-check < 2^32.
- Novelty kind: new_modality
- Measurement type: llm_agent_token_accounting
- Instrument line: GitHub Copilot coding agent production telemetry (Azure OpenAI serving)
- Archive collection: azure_public_dataset
- Novelty evidence: novelty.py --url on the release tag shows only a same-host/tag-prefix match to azure_vm2019_cpu_utilization_readings_f64 (a different dataset: VM CPU, f64). --terms copilot/agentic found nothing in recipes, registry, ledger or downstream. No measurement_type for LLM token accounting appears in --vocabulary, and the type and archive keys have 0 matches. Released 2026, so it cannot be in older downstream pools.
- Homogeneity: Both series are one quantity in one unit (tokens), from a single production service and a single week. Prompt and cached are distinct regimes: cached has exact zeros and cache-reset drops while prompt is a monotone-ish ramp. Builder should keep cached only if the zlsim sibling check passes, otherwise keep prompt alone. Completion tokens (mostly < 65535) and float durations are deliberately excluded.
- Risks: Download/primary ratio is about 40x, because JSON carries per-segment message_metadata. Fallback: if the byte cap bites, use the two smallest days (06-06 and 06-07, 251 MB, about 0.75M calls, about 6 MB primary) or the first N days. Shard and call counts are estimated from the release stats and one decoded 256 KB head. Model labels mix 37 anonymized models, but the token-count process is the same.
- Probe evidence: Release expanded_assets page lists 7 assets (567, 593, 590, 546, 523, 118 and 133 MB). A range GET of the first 256 KB of date.2026-06-07.tar.gz decoded to tar member 'date=2026-06-07/shard-0000.jsonl.gz' (size 5,476,486 B). The first session had 55 LLM calls, prompt 5849 -> 31511 rising, cached 0,0,0,7278,7896,...,0 (miss),5005,25788,..., values verified as ints. Schema.json confirms tokens.prompt and tokens.cached are integer.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_213532_674097.jsonl`).
