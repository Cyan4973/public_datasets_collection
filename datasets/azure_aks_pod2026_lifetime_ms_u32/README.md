# azure_aks_pod2026_lifetime_ms_u32

Per-pod lifetimes (`deleted_time - created_time`, milliseconds, uint32 LE)
from the **Azure Pod Trace 2026**: first-party Azure Kubernetes Service pod
creation/lifecycle records over 7 relative days, released by Microsoft
Azure / MSR with the SIGOPS ATC 2026 paper *Unipool*.

- Source: <https://github.com/Azure/AzurePublicDataset/blob/master/AzurePodDataset2026.md>
- Asset: `AzurePodDataset2026.tar.gz`, release `dataset-pods-2026`,
  1,756,175,802 bytes, sha256 `950386a6...acfe8d` (= publisher `SHA256SUMS`)
- License: CC BY 4.0. The dataset page says: "The data is licensed under the repository's
  Creative Commons Attribution 4.0 license. Code examples follow the
  repository's MIT license."

## What is emitted

One primary series, `pod_lifetime_ms_u32`:

- **Sample** = one archive shard `part_NNNN.csv` = one 15-minute creation
  window (672 windows covering [0, 604,800,000) ms). It holds the lifetime of
  every pod created in that window whose deletion time is known, in
  `invocation_id` order (creation order with the publisher's private tie-break).
- **Value** = `int(deleted_time) - int(created_time)` in ms, the exact integer
  difference of the two native int64 ms columns. The publisher's own reading
  example computes `completed_duration_ms = deleted_ms - created_ms`. The
  "Instance lifetimes" analysis is the headline plot of the publisher's
  notebook. Hence `derived_operational_numeric`.
- The values are ms. Most are whole seconds, but not all (63,602,184 of
  65,801,914 = 96.7% in the full build), so they are not rescaled. The publisher states deletion matching includes lifetimes of at least
  2 s. Realized range is 2,000 to 431,910,000 ms (about 5 days), which uses the upper bytes of
  u32.

Realized scope (build 2026-12-15): 85,570,448 rows minus 19,768,534 blank
`deleted_time` = 65,801,914 values (0 negative, 0 >= 2^32 dropped),
263,207,656 bytes, 672 samples (64,442 to 183,408 values, median 97,466.5).

## What is not emitted

- Blank `deleted_time` rows are dropped and counted. They are not imputed: the publisher says a
  blank is a missing lookup, not necessarily censoring.
- `created_time` (a sorted step curve) and `deleted_time` (offset plus
  lifetime) are not emitted.
- Resource requests and limits are power-of-two floored floats, a different regime, and are
  not emitted. Pseudonymous ids, `num_containers` and booleans are not emitted either.

## Pipeline

- `download.sh`: curl-only. It content-checks LICENSE, the dataset page,
  `schema.json` and `SHA256SUMS`, and checks the release API on a best-effort basis. It then fetches the archive
  resumably (`-C -`, stall limits, up to 30 attempts), pins its size and sha256,
  and decodes the leading tar members (README.md, manifest.json with
  672 shards and the row totals, and the `part_0000.csv` header).
- `build.sh` runs `scripts/build_lifetimes.py`. It streams the archive with
  `tarfile` `r|gz` and checks each member against the per-shard
  bytes/sha256/rows/invocation range in `manifest.json`. It checks the
  header, consecutive ids, and nondecreasing in-window `created_time`. It also requires
  the row totals 85,570,448 and blank-deletion total 19,768,534. Negative or ≥ 2^32 differences are counted and dropped
  (above 1e-4 of the rows is fatal). The output is `samples/<id>/pod_lifetime_ms_u32/part_NNNN.u32`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_lifetimes.py`. It is an independent decoder (zlib,
  a hand-written ustar parser with header checksum, byte splitting and
  `struct`). It requires byte equality with every sample, and re-checks the index
  counters, min/max/distinct, sha256, row-accounting closure, stray
  files and the manifest totals.

Pure standard library. Both parsers were self-tested on a synthetic 3-shard
ustar.gz, including a negative-lifetime row and a tampered sample.

## Citation

Azure Pod Trace 2026, Azure Public Dataset repository. Yu, Saurez, Goiri,
Wang, Fonseca. *Unipool: Efficient Management of Pre-Provisioned Resources
for Container Platforms.* SIGOPS ATC 2026. DOI 10.1145/3828523.3857110.
