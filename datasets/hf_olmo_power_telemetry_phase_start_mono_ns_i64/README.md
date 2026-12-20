# hf_olmo_power_telemetry_phase_start_mono_ns_i64

Per-rank phase timelines of LLM pretraining runs. Each value is the start
time of one instrumented training-loop phase, in ns on the host
`CLOCK_MONOTONIC`. The values are the native Parquet INT64 `start_mono_ns`
column of the OLMo-core Tier-1 zero-sync CUDA-event + host phase recorder
(Schema 6), taken from AI2's *OLMo Training Power Telemetry* dataset
(`jacobmorrison/olmo-training-power-telemetry`, ODC-By 1.0).

## Source and license

- Hugging Face dataset `jacobmorrison/olmo-training-power-telemetry`, pinned
  revision `2059a97dfd04d855797ea50be0387cc35021c947` (2026-12-18, "Publish v8
  full 1-8 node ablation & scaling campaign (45 runs, ...)"), public, not gated.
- License: **ODC-By 1.0**. The only evidence is the dataset card. Its YAML
  front matter has the line `license: odc-by` (README.md, 27,426 bytes, SHA-256
  `5ce9d292...5289`), and the Hub API returns `cardData.license = odc-by`.
  `download.sh` re-checks the card's hash and that line on every run.
  Attribution: AI2 / jacobmorrison, with the dataset URL.
- `DATA_DICTIONARY.md` (pinned too) defines `*_mono_ns` as the host's
  `CLOCK_MONOTONIC` (ns since boot, never slewed). It also lists the phases
  columns.

## What is collected

- **Scope**: 40 of the 45 `runs/<run>/phases.parquet` files: 294,373,908
  download bytes, 11,266,532 rows. These are all the primary `tier1` runs
  except the two calibration staircases. They span 1, 2, 4 and 8 nodes of
  8 GPUs on ai2/holmes (B300) and ai2/jupiter (H100). The models are OLMo 3
  7B/32B, OLMo-hybrid, OLMoE 41B/137B/296B (PP2/PP4, EP8), Qwen3-32B,
  Qwen3-30B-A3B, Qwen3.5-27B and Llama-3-70B TP8. The runs cover
  frequency/AC/sharding/kernel/precision ablations, sync/async checkpointing,
  and fault-restart runs.
- **Excluded**:
  - `v7-calib-*` (2 runs): synthetic GEMM duty staircases with 6 rows per
    rank, not a training loop.
  - The three mirrored `*-full` diagnostic runs. They are separate executions
    in `full` telemetry mode with NCCL Flight Recorder drain steps. They are
    not byte copies of their tier1 baselines, which are kept. Excluding them
    keeps the recipe to one instrumentation mode.
- **Natural record / sample**: the complete phase timeline of one GPU rank in
  one run, i.e. all rows of the file with one `(node, rank)`, in file order.
  Realized: 171 node-runs x 8 ranks = 1,368 samples of 1,006 to 39,282
  values (median 3,680). That is 11,266,532 values and 90,132,256 bytes,
  e.g. 7,308 per rank for dense7b-jupiter-4node and about 26,000 per rank
  for the MoE PP2 runs. All 40 runs have contiguous `(node, rank)` groups
  and zero file-order inversions within a rank, so no rank needed the
  stable sort.
- **Series**: one primary `start_mono_ns_i64`, written unchanged as
  little-endian int64. There is no rebasing, delta encoding or tiling.
  `end_mono_ns`, the `*_wall_ns` columns, `start_rel_s` and `dur_ms` are
  redundant transforms of the same events and are not emitted. Neither are
  rank, node and step identifiers, or the power/telemetry tables.

## Homogeneity notes

Every value is a phase start from one recorder, on the host monotonic clock,
in ns. Every rank timeline interleaves two clock domains:

- GPU CUDA-event rows, about 97-99% of rows, which sit on the ~1953 ns
  (1/512 ms) CUDA event-resolution lattice relative to their anchor.
- Host rows (`data_load_wait`, `metrics_flush`, `gc`, `ckpt_*`, `eval`), which
  are exact host ns.

That mix is the recorder's natural output in every sample, not a bundle of
regimes. Absolute values range from about 2e14 to 3.8e15 ns (hosts 2-44 days
after boot) because each host's boot time differs. This is intrinsic to
"start_mono_ns as found".

## Ordering

In the probed files, each run's rows are contiguous per `(node, rank)`, and
each rank is chronological. Ties are allowed: about 0.1-0.7% of starts tie.
Probed runs: v8-dense7b-jupiter-4node, v8-moe41b-holmes-2node-pp2 and
v7-freq-fast-jupiter-2node.

`build.sh` does not assume this for every run. It groups rows by key keeping
file order. If a rank has file-order inversions, it stably sorts that rank by
`start_mono_ns` and records the inversion count per sample
(`file_order_inversions` in the index). It also logs whether each run's groups
are contiguous.

## Scripts

- `discover.sh` + `scripts/discover_pins.py`: a one-off. They list the run
  directories, read every phases footer with suffix-range GETs, and write
  `pins.tsv` (decision, size, LFS SHA-256, num_rows, row groups,
  start_mono_ns null count and min/max).
- `download.sh`: fetches the card, the data dictionary and the 40 kept files.
  It uses resumable curl with stall bounds and checks SHA-256. A Parquet
  preflight then checks the schema, writer, types, nulls, row counts and
  footer statistics.
- `build.sh`: re-checks the input hashes, then decodes and writes the samples
  and `index/<id>/samples.jsonl`.
- `verify.sh`: re-decodes everything, partitions the rows with an independent
  algorithm, byte-compares every sample, recomputes every index field and
  checks the manifest counts.
- `scripts/olmopq.py`: pure-stdlib Parquet reader, taken from the accepted
  ORFEO reader, with a zstd CLI fallback added. `scripts/selftest_olmopq.py`
  is its synthetic round-trip and corruption self-test.

Parser validation: datasets-server `/filter` rows (rank 7 step 80) of
v8-moe41b-holmes-2node-pp2 (157 rows) and v7-freq-fast-jupiter-2node (17 rows)
are identical to the decoded rows.

## Early breadth check

Before the recipe was written, the screener asked for a Strict v2
`zlsim.py gate` run on 48 rank timelines from two runs
(v8-dense7b-jupiter-4node, v8-moe41b-holmes-2node-pp2). The verdict was **OK**:

| Nearest family | fdist | d_bf |
|---|---:|---:|
| hisparc ns triggers | 0.26 | 0.57 |
| jpl_cad_jd | 0.26 | 0.61 |
| crossref_indexed_ts_u64 | 0.58 | 0.11 |
| google_clusterdata2011 | 0.64 | 1.34 |

None of them is a clone. The production gap was -6.5%, best_bf 3.46 with
`zl.delta_int`.

## Strict v2 on the full build

`tools/autocollect/strict_v2.py gate` on all 1,368 built samples returns
**OK**. There are no clones, sibling clones, fill warnings or interleave
warnings. best_bf is 3.32 (`zl.delta_int`), the production gap is -6.05% and
mode_share is 0.0012. Nearest families:

| Nearest family | fdist | d_bf | c_top3 |
|---|---:|---:|---:|
| tr_train jpl_cad_jd | 0.28 | 0.57 | 0.57 |
| gmn_meteor beg_julian_date_tdt_f64 | 0.28 | 0.23 | 0.23 |
| hisparc ext_timestamp_ns_u64 | 0.30 | 0.52 | 0.52 |
| tr_train crossref_indexed_ts_u64 | 0.58 | 0.07 | 0.16 |
| google_clusterdata2011 task_event_time_us_u64 | 0.63 | 1.39 | 1.53 |
