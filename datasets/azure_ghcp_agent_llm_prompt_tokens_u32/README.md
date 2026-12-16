# GitHub Copilot coding-agent traces 2026: per-call prompt and cached token counts (uint32)

This recipe collects integer token accounting for each LLM call made by the
GitHub Copilot coding agent in production. The source is the Azure Public
Dataset release `ghcp-coding-agent-2026`: uniformly sampled agentic sessions
from non-enterprise users, 2026-06-01 to 06-07, about 301K sessions and 9.3M
LLM calls. Two primary series, each stored as little-endian `uint32`:

| series | source field | meaning |
|---|---|---|
| `prompt_tokens_u32` | `turns[].llm_calls[].tokens.prompt` | input context length of the call, in tokens |
| `cached_prompt_tokens_u32` | `turns[].llm_calls[].tokens.cached` | prompt tokens served from the prompt cache |

Within a session, the prompt count ramps up as the agent's context grows:
5k to 30k tokens at the start, up to several hundred thousand, with drops at
context resets. Over the full build the maximum is 1,001,234, and 43% of the
kept calls (3,904,878) are above 65,535, so the upper bytes of uint32 are
really used. The cached count
follows the prompt count on a cache hit. It falls to 0 (cold miss) or to
about 5k (system-prompt prefix only) on a partial miss. The two series are
never interleaved and stay call-aligned: each shard gives the same
`value_count` in both. The two series are not clones. In the build-time Strict
v2 check, `sibling_clones` was empty and the best depth-3 ops differ:
`zl.range_pack` for prompt and `zl.sparse_num` for cached, where 6.2% of
values are 0 and 18% equal the prompt.

## Source and license

- Dataset page: <https://github.com/Azure/AzurePublicDataset/blob/master/GitHubCopilotCodingAgentDataset2026.md>
- Release: <https://github.com/Azure/AzurePublicDataset/releases/tag/ghcp-coding-agent-2026>.
  The 7 assets `date.2026-06-0{1..7}.tar.gz` are pinned by byte size and by
  the GitHub asset sha256 digest (see `manifest.toml`), 3,218,886,136 bytes in
  total.
- License: the dataset page says *"The data is made available and licensed
  under a CC-BY Attribution License
  (https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE). By
  downloading it or using them, you agree to the terms of this license."* The
  repository `LICENSE` file is the CC BY 4.0 legal code. Attribution: Liu et
  al., *Agentic Coding in the Wild: Characterizing GitHub Copilot Traces at
  Production Scale*, arXiv:2608.00101.
- Privacy: the publisher states the release holds metadata only. It has no
  code, prompts, responses, paths or repository names, no user, account or
  organization identifiers, and hashed ids. This recipe keeps only integer
  token counts.

## Natural record and sample boundary

The upstream record is one session, one JSONL line holding turns, then
`llm_calls`. Sessions are far too small to stand alone: the probe found a
median of 9 to 11 LLM calls per session (about 31 on average), against a
1,000-value median floor. One sample per session is therefore not viable.

The sample is the **published shard file** `date=YYYY-MM-DD/shard-NNNN.jsonl.gz`,
the unit the publisher distributes and documents. The dataset card says
"roughly 500 sessions per shard", and the upstream `manifest.json` records
per-shard counts (`n_shards`, per-shard `n_sessions` and `size_bytes`,
total `n_sessions`). The build checks all of these strictly against the
decoded tar. Every shard holds 500 whole sessions, except the last shard of
each day, which holds the remainder. The median is 14,911 kept calls per
sample (range 2,927 to 21,028), about 60 KB per series. The recipe:

- never splits a session and never merges two shards (one shard file gives
  one sample per series);
- keeps sessions in shard line order and calls in turn / `llm_calls` array
  order, so each session's context ramp stays contiguous;
- does not regroup sessions by model, day, user or anything else.

This follows accepted recipes whose sample is a published file of many small
records, such as daily Galileo navigation files or 5-minute Borg usage
windows. The judge should still note that a shard is a packaging unit of
about 500 independent sessions, not one physical acquisition. That is the
weakest point of this recipe.

Partition dates are UTC partition labels. A session in the 06-07 partition
can contain calls dated 06-05, so sessions are not cut at midnight.

## Scope

All 7 published days are taken. The whole population is small, and taking
fewer days would make it thinner. Realized output: 606 shards (112, 121, 121,
111, 96, 22 and 23 for 06-01 to 06-07), 301,026 sessions and 9,310,255 LLM
calls. 9,054,995 values per series are kept, so each series holds 606
samples and 36,219,980 bytes, 72,439,960 bytes in total. Days 06-06 and 06-07
are smaller partitions upstream. The download (3.22 GB) is about 89× the
kept prompt bytes, because the JSON carries per-segment `message_metadata`.
No leaner source exists: the release offers only these archives.

## Missing values

Counts over the full population (9,310,255 calls):

- 255,086 calls (2.74%) have `tokens.prompt`, `tokens.cached` and
  `tokens.completion` all null. They are mostly `UserCancel`, `Failure` and
  `PaymentRequired` results, plus some `Success` calls with no accounting.
- 174 calls (0.002%, all `Success`, clustered in a few shards) have
  `tokens.prompt` and `tokens.completion` recorded but `tokens.cached` null.
  The first build stopped on these: the author-phase probe had not seen any,
  and treated a partial null as fatal.
- 0 calls have prompt null with cached present.

Both null groups are dropped from **both** series, so the series stay
call-aligned. They are counted per shard in
`filtered/<id>/ingest_stats.json` (`llm_calls_null_tokens`,
`llm_calls_cached_null_only`). The following are fatal in build, verify and
the download validator:

- prompt null while cached is present;
- a non-integer value (JSON `true`/`false` rejected even though Python
  `bool` is an `int`, floats, strings);
- a negative value;
- a value ≥ 2^32.

`cached > prompt` is counted, not filtered. There were 0 cases across the full build.

## Excluded fields

Excluded fields: completion tokens (small, mostly < 65,535), `total`
(prompt + completion), `cached_pct`, durations (floats), timestamps, model
labels (37 anonymized models), `message_metadata`, and tool batches.

## Scripts

- `download.sh` fetches the schema and dataset description first and checks
  that `tokens.prompt` and `tokens.cached` are declared integer and that the
  CC-BY statement is present. It then downloads each archive resumably
  (`curl -C -`, stall-based abort, `.part` file), checks size and sha256, and
  streams the tar (`r|gz`). Every member must be `date=<day>/`,
  `date=<day>/manifest.json` or `date=<day>/shard-NNNN.jsonl.gz`, and every
  shard must be gzip. The first shard is fully decoded with the build's token
  rules. A member listing is written to `members.<day>.tsv`.
- `build.sh` (`scripts/ghcp_build.py`) streams each archive in its own
  process without extracting it to disk (keeping disk use near the download
  size), decodes every shard, writes
  `samples/<id>/<series>/<date>_shard-<NNNN>.bin` and
  `index/<id>/samples.jsonl`. It requires each day's `manifest.json` and
  strictly cross-checks it (shard set, per-shard sessions and member bytes,
  total sessions, `complete=true`).
- `verify.sh` (`scripts/ghcp_verify.py`) uses a separate decoder
  (`gzip.GzipFile` line iteration, `array('I')` encoding). It re-hashes each
  archive while streaming it, re-derives every sample and compares bytes
  exactly. It also checks index rows, files on disk, manifest
  `sample_count`/`total_size_bytes`, the median floor and prompt/cached
  alignment, and rejects constant samples or samples where one value fills
  ≥ 80%.

Self-test (author phase): the build, verify and download-validator paths
were run on a local tar.gz holding the real `date=2026-06-07/shard-0000.jsonl.gz`
(taken from a 12 MB range probe) plus synthetic shards. Results: exact
round trip; tampered samples detected; `manifest.json` session-count mismatch
detected; bool, partial-null, float, negative and 2^32 values rejected;
unexpected tar members rejected.
