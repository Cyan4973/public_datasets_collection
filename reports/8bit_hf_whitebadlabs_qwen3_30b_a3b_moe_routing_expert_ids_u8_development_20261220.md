# Qwen3-30B-A3B MoE router expert-selection uint8 development

## Outcome

Accepted `hf_whitebadlabs_qwen3_30b_a3b_moe_routing_expert_ids_u8`. This is the corpus's first family of runtime mixture-of-experts routing decisions. For every token and each of its 48 MoE layers, Qwen3-30B-A3B's learned router picks 8 of 128 routed experts. The family records those picks for 1,200 greedy vLLM inference requests.

The MoE-related families already accepted (gpt-oss MXFP4 E2M1 codes and E8M0 scales, DeepSeek FP8 shared-expert codes, NVFP4 scales) are static weight parameters. This family records the model's per-token discrete decisions instead.

Categorical symbol streams are already an accepted modality: commaai VQ codebook tokens, ChromHMM states, semantic labels and palette indices. The novelty is therefore a **new quantity**, not a new modality.

## Source and rights

- Source: Hugging Face dataset `whitebadlabs/moe-routing-traces`, subset `qwen3moe`, pinned revision `7dd8d9cca234d89d4a39fe714855a04beff48477`.
- `qwen3moe_v1.npz`: 461,409,578 B, SHA-256 `e9e4333e5b52539b10d6d49f8a944e219c3626c2b6c69660adfe29c789e7e48a` (the HF LFS oid).
- `qwen3moe_v1.json`: 303,295 B, SHA-256 `692b4075…`.
- `README.md`: 5,806 B, SHA-256 `e15fca5b…`.
- License: CC-BY-4.0. The card YAML says `license: cc-by-4.0`, and the License section says "CC-BY-4.0 for the traces (our measurements)". Qwen3-30B-A3B is Apache-2.0. Prompt sources (GSM8K, WildChat-1M, github-code-clean) keep their own licenses and are not redistributed. Upstream ships no text and no token ids.

## Shape and conversion

- The npz is a ZIP of 2,387 STORED NPY members, `ids_<r>_prefill` and `ids_<r>_decode`, each `'<u2'`, C order, `(rows, 48, 8)`.
- One natural record is one inference request. Its sample is the prefill rows (one per prompt token) followed by the decode rows (one per generated token except the last), in native `[token, layer, pick]` C order. Picks stay in router selection order.
- Values are asserted < 128, and every group of 8 is asserted to hold distinct experts. The values are then narrowed losslessly from u16 to u8. Upstream uses u16 only because other subsets have up to 384 experts.
- 13 code requests generated a single token and have no decode member. Their samples are prefill only, which is allowed only when `completion_tokens == 1`.
- The row counts reconcile for every request: prefill = `prompt_tokens`, decode = `completion_tokens − 1`, and the sum is `routed_rows`. The card table's 258,718 decode tokens is exactly 1,200 more than the stored 257,518, one per request, because the last token is never fed back.

## Accepted output

- Samples: 1,200 (400 math, 400 chat, 400 code; 905 calib, 295 holdout)
- Routed tokens: 342,464 prefill + 257,518 decode = 599,982
- Primary values = bytes: 230,393,088 (uint8)
- Sample size: min 23,040 / median 129,408 / max 900,480 values (60 / 337 / 2,345 tokens)
- Alphabet: all 128 expert ids present in every sample; pooled share 0.50%–1.17%; H0 6.983 bits
- Aggregate SHA-256: `3f325796144cc520c9e848fafa828e7d94cfddf95c80a55981edca84120bf32a`
- Strict v2: **OK**. Nearest is the local `giab_hg002_pacbio_rsii_bax_deletion_qv_u8:merge_qv_u8` (fdist 0.2008, d_bf 0.373, c_top3 0.355). best_bf is 1.17 (top op `zl.field_lz`) and transformer gap −2.59%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and it succeeded (19 s, `verify_ok samples=1200 total_values=230393088`). verify re-derives every sample with its own ZIP/zip64 reader (CRC-32 per member), an exact NPY header match and a `struct '<H'` decode, then compares byte for byte. build.sh and verify.sh read only `.data/downloads`, and none of the scripts make network calls or hold credentials.
- **Bytes** (60 random samples, 1.43M top-8 groups):
  - 0.003% of groups are ascending, about the 1/8! expected by chance, so the order is the router's own.
  - Per-pick H0 rises from 6.942 at pick 0 to 6.986 at pick 7, which fits score order.
  - Per-layer H0 runs from 6.58 to 6.84, with a different hot expert in each layer.
  - Overlap between a token's 8-expert set and the previous token's set in the same layer: 3.76 in prefill and 3.54 in decode, against 0.5 at random.
  - By layer, that overlap is 1.11 at layer 0 (token-driven), about 3.7 in the middle layers and 2.44 at layer 47.
  - The same token's sets in adjacent layers overlap by 0.52, i.e. random.
  - No row repeats inside any request, so greedy loops leave no degenerate runs.
  - 592,891 of 599,982 rows are distinct. Shared leading prompt rows between requests total 1.7%.
  - Two WildChat prompts were submitted twice. Their samples share 784 and 576 leading rows (vLLM 16-token prefix-cache blocks), then diverge. That is an upstream artifact covering 0.2% of samples.
  - Per-sample zlib −9 gives 0.84–0.86 and xz −9 gives 0.77–0.80.
- **Numeric genuineness:** expert indices are nominal codes, but they are the payload itself, not record keys. Each index names a fixed per-layer expert whose identity persists, and the stream has strong measured structure. That is consistent with the accepted categorical families (`commaai_commavq_driving_video_vq_tokens_i16`, `encode_roadmap_chromhmm18_state_bins_u8`, `gooseex_alice_lidar_point_semantic_class_u8`, `freedoom_v0130_wad_palette_index_textures_u8`).
- **Rights:** I read the pinned README myself; its CC-BY-4.0 grant covers the traces. Caveat: the manifest's `usage_notes` sentence that the WildChat prompts "cannot be reconstructed" from learned-router ids overstates what is known. Inversion against the open model weights is plausible in principle. The exposure is bounded by WildChat-1M itself, a public PII-redacted ODC-BY release, so it does not block acceptance.
- **Novelty:** novelty.py `--terms` (whitebadlabs, moe-routing, routing, moe_, mixture_of_experts, router_, expert_ids…) found no local, registry, ledger or downstream MoE-routing family. `--type`, `--instrument` and `--archive` each returned 0. `--url` mode crashes on a malformed URL elsewhere in the corpus (a tooling bug), so I covered that check with a manual grep of manifests, the registry and the ledger.
- **Homogeneity:** one model, one engine configuration and one alphabet (top-8 of 128 across 48 layers). The sibling subsets with other expert counts and top-k values are excluded.
- **Volume:** the whole subset population is collected. The 2× download-to-output ratio comes only from the upstream u16 storage.
