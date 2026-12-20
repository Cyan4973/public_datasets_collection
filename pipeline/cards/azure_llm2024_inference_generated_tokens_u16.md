# Azure LLM Inference Trace 2024 (Microsoft Azure Public Dataset, DynamoLLM HPCA'25, CC BY 4.0): Per-Request Generated (Output) Token Counts of Two Production LLM Inference Services (Code and Conversation), May 10-19 2024, One Service x UTC Day per Sample, Native Integer Counts as UInt16 (optional second primary: per-request ContextTokens)

- Candidate id: `azure_llm2024_inference_generated_tokens_u16`
- Width: uint16
- Quantity: GeneratedTokens = number of output tokens generated for each production LLM inference request, in invocation-timestamp order (optional second primary series: ContextTokens = number of input/context tokens of the same request, bounded by the ~8k model context).
- Source: https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md
- Resources: https://github.com/Azure/AzurePublicDataset/releases/download/dataset-llm-2024/AzureLLMInferenceTrace_code_1week.csv, https://github.com/Azure/AzurePublicDataset/releases/download/dataset-llm-2024/AzureLLMInferenceTrace_conv_1week.csv, https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE
- License: CC-BY-4.0
- License evidence: https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md
- License quote: ### License: The data is made available and licensed under a [CC-BY Attribution License](https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE). By downloading it or using them, you agree to the terms of this license.
- Natural record: One inference service (code or conv) x one UTC day of the released one-week trace: every request's GeneratedTokens in TIMESTAMP order (about 2.4M requests per code-day, about 3.9M per conv-day). The two release files are the publication units; the day split is the builder's choice (the alternative is 2 whole-week samples of 17M and 27M values).
- Estimated samples: 16
- Estimated primary values: 44,000,000
- Estimated download bytes: 1,827,184,847
- Estimated primary bytes: 88,000,000
- Decode path: curl -fL -C - the two pinned release CSVs (Content-Length 691,989,454 and 1,135,195,393). Python stdlib csv: header TIMESTAMP,ContextTokens,GeneratedTokens. Parse the ISO timestamp with datetime.fromisoformat to assign the UTC day, int() the counts, check 0 <= v <= 65535 (fail otherwise), and struct.pack('<%dH') per service-day. No missing values are expected; reject malformed rows.
- Novelty kind: new_source
- Measurement type: llm_inference_request_tokens
- Instrument line: Azure OpenAI production LLM inference services request logging (code-completion and conversation services, May 2024)
- Archive collection: azure_public_dataset
- Novelty evidence: novelty.py (run via a tolerant wrapper because --url crashes on a malformed corpus URL) finds no term matches for LLMInference/GeneratedTokens/DynamoLLM in recipes, registry, ledger or downstream. The URL matches only other Azure dataset pages (pod 2026, functions 2019/2020, GHCP 2026, VM 2019), so this release file is new. The nearest family is azure_ghcp_agent_llm_prompt_tokens_u32 (32-bit, agentic Copilot prompt tokens, a different trace). There is no LLM-request token family at 16 bits; measurement type llm_inference_request_tokens is absent from the vocabulary.
- Homogeneity: One quantity (output tokens per request), one unit (tokens), one generation process (production LLM serving). Code and conversation services have different distributions (in the probed slices: code median 9, conv median 39). Both are the same quantity and lattice, but the builder may keep them as separate series if Strict v2 flags a sibling split. ContextTokens, if emitted, must be its own series and never interleaved with GeneratedTokens.
- Risks: (1) Values are close to independent heavy-tailed counts per request. A similar distribution-only stream (ENCODE ATAC TLEN) was rejected as a Strict v2 clone of CNC vibration, so the gate outcome is uncertain. GeneratedTokens is the stronger series (mass at 1-10, zlib 1.7-2.2x); ContextTokens is near-noise (zlib 1.16-1.18x) with a truncation pile-up near 7,680-7,690 and may be redundant. (2) The day split of a continuous trace could be read as sharding; whole-week files give only 2 samples. (3) The kept fraction is about 5-10% of the 1.83 GB CSV download, but the absolute kept signal is large (88-176 MB). (4) The conv file starts 2024-05-12, so day coverage differs per service.
- Probe evidence: 2026-12-19: HEAD with -L on both release assets returned HTTP/2 200, content-length 691989454 (code) and 1135195393 (conv). A range GET of bytes 0-400 shows the header TIMESTAMP,ContextTokens,GeneratedTokens and rows like '2024-05-10 00:00:00.009930+00:00,2162,5'. A 2 MB slice at byte offset 300M of each file gave: code n=48,629 gen pct[0,10,50,90,99]=[1,1,9,42,286] max 3409, 568 distinct, u16 zlib 2.24x; ctx max 7691, zlib 1.16x. conv n=48,132 gen median 39, p99 756, max 1200, zlib 1.66x; ctx max 7994. Every value fits u16.

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_16bit/scout.20261219_223421_415264.jsonl`).
