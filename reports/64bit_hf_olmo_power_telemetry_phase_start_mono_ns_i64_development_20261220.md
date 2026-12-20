# OLMo training phase start_mono_ns int64 development

## Outcome

Accepted `hf_olmo_power_telemetry_phase_start_mono_ns_i64`. The recipe collects per-GPU-rank phase timelines from the OLMo-core Tier-1 zero-sync CUDA-event and host phase recorder (Schema 6). The data comes from AI2's *OLMo Training Power Telemetry* dataset. Each value is the measured start time of one training-loop phase occurrence on one rank. Phases include mb_fwd/mb_bwd, lm_head fwd/bwd, pipeline chunks and p2p, optim, grad_clip, checkpoint stages, eval, data_load_wait, metrics_flush and gc. Times are in ns on the host CLOCK_MONOTONIC.

The modality is not new: 64-bit monotone event timestamps already exist locally (HiSPARC ns triggers, google_clusterdata2011, DAVIS346, the TU Wien GNSS family) and downstream (binance/crossref ts, jpl_cad_jd). The source and quantity are new: there is no ML-training-loop phase timing anywhere in the corpus. Novelty kind: `new_content_same_modality`. Strict v2 verdict: OK.

## Source and rights

- Source: Hugging Face dataset `jacobmorrison/olmo-training-power-telemetry`, pinned revision `2059a97dfd04d855797ea50be0387cc35021c947` (2026-12-18), public and not gated.
- Inputs: 40 `runs/<run>/phases.parquet` files, 294,373,908 bytes, each pinned by its LFS SHA-256 in `pins.tsv`. Written by parquet-cpp-arrow 26.0.1, ZSTD, 1-2 row groups.
- License: ODC-By 1.0. The dataset card (27,426 bytes, SHA-256 `5ce9d292...5289`, re-checked by `download.sh` on every run) has `license: odc-by` in its YAML front matter. The card has no gating or other terms.
- Attribution: AI2 / jacobmorrison and the dataset URL, recorded in the manifest.
- Schema evidence: the pinned `DATA_DICTIONARY.md` defines `*_mono_ns` as the host CLOCK_MONOTONIC in ns since boot.

## Shape and conversion

- Natural record: one sample is the complete phase timeline of one (run, node, rank), that is, all rows of a run's phases table with that key, in file order.
- Ordering: in all 40 runs the (node, rank) groups are contiguous and chronological, with 0 file-order inversions. The stable-sort fallback was never used.
- Conversion: the native INT64 `start_mono_ns` column is written unchanged as little-endian int64. There is no rebasing, delta encoding, scaling or tiling.
- Decoder: a pure-stdlib Parquet reader handles the thrift footer, ZSTD pages (with a zstd CLI fallback), PLAIN and dictionary pages, and dictionary overflow to PLAIN. It has a synthetic round-trip and corruption self-test.
- Single series: `end_mono_ns`, the `*_wall_ns` columns, `start_rel_s`, `dur_ms`, identifiers and the power tables are not emitted.
- Excluded runs:
  - `v7-calib-holmes-1node` and `v7-calib-jupiter-1node`: synthetic GEMM duty staircases with 6 rows per rank.
  - The three `*-full` diagnostic runs: they use a different telemetry mode with NCCL Flight Recorder drain steps. Their tier1 baselines are kept.

## Accepted output

- Runs: 40, which is 171 node-runs × 8 ranks.
- Primary samples: 1,368
- Primary values: 11,266,532
- Primary bytes: 90,132,256
- Sample size: minimum 1,006 values (v7-fault-jupiter-2node), median 3,680, maximum 39,282 (v8-moe-jupiter-4node).
- Value range: 197,902,213,283,321 to 3,800,154,393,754,270 ns. The per-sample maximum needs 48-52 bits.
- Rank timeline spans: 640-2,337 s, median 1,316 s.
- Tied starts per sample: 0-3.5%, median 0.44%.
- Aggregate SHA-256 of the samples in sorted path order: `0aa1ee7a043606df4bf924765f26af8c1db9e9477e0b2011783d8d9d9d14af58`
- Strict v2: OK.
  - best_bf 3.32 (`zl.delta_int`), production gap -6.05%, mode_share 0.0012.
  - Nearest neighbours: jpl_cad_jd fdist 0.28 / d_bf 0.57; gmn_meteor beg_julian_date fdist 0.28; hisparc ext_timestamp_ns fdist 0.30.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py` myself: PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: `verify_ok samples=1368 values=11266532 bytes=90132256 runs=40`.
- **build.sh is local-only:** its only external call is a local `zstd -d` subprocess fallback; there is no network code and there are no credentials.
- **Independent decode check:** a datasets-server `/filter` probe (v8-dense7b-jupiter-4node, rank 4, step 80) returned 20 rows. All 20 `start_mono_ns` values appear in the decoded `jupiter-cs-aus-124__rank04` sample, in order. The rows in between are step-79 tail rows.
- **Bytes:**
  - Deltas show nested microbatch/step periodicity.
  - Sub-us quantization is multiples of ~488 ns (2^-11 ms float32 CUDA elapsed time), identical on B300 and H100 and in the early and late parts of each sample. So there is one lattice, not a mix of regimes.
  - Sibling ranks share no exact values. Concatenating two ranks' delta streams saves only 1.9-4.8% under xz, and 0.8-6% across nodes, so they are not near-duplicates.
  - All payload hashes are distinct.
- **Rights:** I read the card myself. The only license statement is `license: odc-by` in the YAML, and there are no conflicting terms. Hostnames are cluster machine names, not personal data.
- **Novelty:**
  - `novelty.py --url` crashes on any input with 'Invalid IPv6 URL', because some corpus recipe URL is malformed. This is a tool bug unrelated to this candidate.
  - Instead, `--terms` (olmo, jacobmorrison, start_mono_ns, power_telemetry, cuda_event, phase_timeline) and a grep of datasets/staging/attempts/pipeline find no other use of this repository or quantity.
  - `--type` gpu_training_phase_event_timestamps has 0 members.
  - The 64-bit timestamp modality is already represented, hence `new_content_same_modality`.
