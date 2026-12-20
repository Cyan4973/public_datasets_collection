# Google clusterdata-2011-2 task-event timestamp uint64 development

## Outcome

Accepted `google_clusterdata2011_task_events_time_us_u64`: the scheduler event timestamps of the Google Borg cluster trace **clusterdata-2011-2** (trace version 2.1). The source field is `task_events` field 1 `time`, in integer microseconds on the trace clock, which starts at 600 s. Each sample is one publisher part file, stored as raw little-endian `uint64`.

This family is distinct from the accepted `google_clusterdata2011_task_usage_f32`:

- **That recipe:** float32 cycles-per-instruction and memory-accesses-per-instruction from the `task_usage/` files.
- **This recipe:** the point process of task state-transition events (SUBMIT, SCHEDULE, EVICT, FAIL, FINISH, KILL, LOST, UPDATE) from the `task_events/` files, at 64 bits.

The novelty is labelled `new_quantity` (same trace, different file set and quantity), not `new_source`.

## Source and rights

- **Source:** the official public bucket `gs://clusterdata-2011-2`, fetched anonymously over `storage.googleapis.com`.
  - Trace generated 2014-11-18 09:58Z, per the bucket README.
  - `task_events` is 500 gzip CSV parts, 1,624,496,362 bytes.
- **Selection:** parts 5, 15, …, 495 (every 10th part, offset 5), 150,904,056 compressed bytes.
  - Each part is sha256-pinned against the bucket's own `SHA256SUM`, with size and md5 cross-checked against the GCS JSON listing.
- **License:** CC BY 4.0. `ClusterData2011_2.md` in google/cluster-data says: "The data and trace documentation are made available under the CC-BY license. By downloading it or using them, you agree to the terms of this license." The same page names the `clusterdata-2011-2` bucket.
  - `download.sh` re-fetches and content-checks that text on every run.
  - The accepted task_usage recipe cites the same grant.
- **Safety:** job and task IDs, machine IDs, user and name hashes (already obfuscated upstream), priorities and resource requests are all dropped. Only timestamps are emitted.

## Shape and conversion

- **Natural record:** one task_events part file, which is the publisher's fixed trace-time slice. Part *k* covers `[600 s + k·5,011.2 s, 600 s + (k+1)·5,011.2 s)`.
- **Conversion:** for each pinned part, column 1 is converted with `int(token)` and packed `<Q` in file order. Nothing is sorted, de-duplicated, delta-coded or rescaled.
- **Missing-value policy:**
  - The trace sentinels `0` and `2^63-1` are dropped and counted. None occurred, because the sentinel-bearing parts 0 and 499 are not selected.
  - Any value outside the part's slice is fatal.
  - A decreasing value is fatal.
  - Equal adjacent values (concurrent events) are kept.
- **Width:** the schema types `time` as INTEGER. Values need 42 bits, so `uint64` is the native width and the upper 32 bits are used in every value.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 50 |
| Primary values | 13,324,482 |
| Primary bytes | 106,595,856 |
| Minimum sample | 70,280 values (part 115) |
| Median sample | 226,291.5 values |
| Maximum sample | 1,219,296 values (part 175) |
| Value range | 25,656,193,905 to 2,486,154,712,860 µs |
| Median per-part gap | 3–15 µs |
| Maximum per-part gap | 3.9 s to 757 s (757 s in part 155, 400 s in part 255) |
| Equal adjacent values kept | 9,412 |
| Sentinels dropped | 0 |
| Distinct share | 0.999 mean |

- Aggregate SHA-256 of the samples, concatenated in index order: `0ff8b27062892c2ad00ce662bef496b4aeb2df3f7b461519dcb3cc6cb83d6797`
- Strict v2 verdict: **OK**.
  - The nearest family is `nist_belltest_2015_timetagger_find_sync_timetags_u64`, at fdist 0.298, d_bf 0.49 and c_top3 0.71.
  - Best bruteforce ratio 13.27 with `zl.delta_int`; transformer gap −2.65%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself and it succeeded. It re-derives every sample byte for byte with a separate parser (raw zlib, byte split, `struct '<Q'`).
- **My own decoder:** an independent third decoder (`gzip.open` plus split) matched part 115 exactly: 70,280 values, event types 0–5 present.
- **Bytes:** I inspected 8 samples with `struct`.
  - Every value sits inside its part's slice, and the stream is non-decreasing.
  - Last-digit histograms are flat, with no decimal tick lattice (about 90% of values have no trailing zero).
  - Gaps are heavy-tailed and bursty.
  - All 50 sample hashes are unique and no sample is degenerate.
- **Index claims:** recomputed from the index; every README and builder claim matches (counts, gap ranges, distinct share, equal-adjacent total).
- **Rights:** I read the license page myself; its sha256 matches the manifest pin and it covers the trace data in this bucket.
  - No credentials appear in any script.
  - `build.sh` reads only sha256-checked local files.
- **Novelty:** checked with `novelty.py --terms`, `--type`, `--instrument`, `--archive` and `--vocabulary`, plus a hand grep of all manifests. `--url` crashed on another recipe's bracketed URL, which is a tooling bug.
  - The only overlap is the same-trace `task_usage_f32` recipe, with different files and a different quantity.
  - Downstream monotone u64 timestamp families exist, but Strict v2 measured them as not clones.
- **Volume:** a 1-in-10 systematic subset at about 107 MB. The full column, about 1.15 GB of uint64, would exceed the 1 GB cap, so the subset is sized to downstream's roughly 100 MB family sampling.
- **Cosmetic note:** `median_gap_us` is sometimes a float (e.g. 9.0) when a part has an even number of gaps. This is documentation only.
