# google_clusterdata2011_task_events_time_us_u64

Scheduler event timestamps from the Google Borg cluster trace
**clusterdata-2011-2**: field 1 `time` of the `task_events` table, in
integer microseconds, stored as raw little-endian `uint64`. Each sample is
one task_events part file.

- Source: <https://github.com/google/cluster-data/blob/master/ClusterData2011_2.md>,
  public anonymous bucket `gs://clusterdata-2011-2` (via `storage.googleapis.com`).
- License: CC BY 4.0. The trace page says: "The data and trace documentation
  are made available under the CC-BY license". `download.sh` re-checks that
  text on every run.
- Novelty: a **new quantity** from a trace that is already collected, not a new
  source. The accepted `google_clusterdata2011_task_usage_f32` takes float32
  CPI/MAI from the `task_usage/` files. This recipe uses the `task_events/`
  files and their timestamp column.

## Selection and natural record

The 500 `task_events` parts are fixed trace-time slices. Part *k* covers
`[600 s + k·5,011.2 s, 600 s + (k+1)·5,011.2 s)`. The trace starts at 600 s
and runs 29 days, to 2,506,200 s. The heads of parts 5, 255 and 495 match
this window to within a fraction of a second. The recipe takes every 10th
part, 5, 15, …, 495, which gives 50 samples spread evenly over the month. It
skips parts 0 and 499, which hold the before-trace (`0`) and after-trace
(`2^63-1`) sentinel events. The download is 150,904,056 bytes (9.3 % of
task_events).

Realized output (build of 2026-12-20): 50 samples, 13,324,482 uint64 values,
106,595,856 bytes. Samples hold 70,280 (part 115) to 1,219,296 (part 175)
values, with a median of 226,291.5. No sentinels were dropped. 9,412 equal
adjacent timestamps were kept, and no part decreases. Median per-part gaps are
3 to 15 µs. Maximum gaps are 3.9 s to 757 s; the longest are in parts 155
(757 s) and 255 (400 s), which look like trace or scheduler outages. Distinct
values average 99.9 % per sample.

## Conversion

- Only column 1 is used, kept in file order. Rows are never sorted or
  de-duplicated.
- Sentinels `0` and `2^63-1` are dropped and counted per part. None are
  expected in these parts.
- Every other value must fall inside the part's slice and be ≤ 2.6e12;
  anything else is fatal.
- Values must be non-decreasing; a decrease is fatal. Equal adjacent values
  (concurrent events) are kept and counted.
- Each value is packed `<Q` into
  `samples/<id>/task_event_time_us_u64/part-NNNNN.u64`.
- Job and task IDs, machine IDs, user hashes, event types, priorities, the
  resource requests and flags are not emitted. The event-type histogram goes
  to `filtered/<id>/ingest_stats.json` as documentation only.

## Scripts

- `download.sh` fetches and checks these files:
  - the license page, checked for the CC-BY text;
  - `schema.csv`, `README` and `SHA256SUM`, pinned by sha256;
  - the GCS JSON listing, best effort, checked for 500 parts and the pinned
    size/md5 of each part;
  - the 50 parts, fetched resumably with stall detection, then checked by
    size and sha256 and by a head check (13 fields, times inside the slice).
- `build.sh` runs `scripts/build_parts.py` (gzip + csv streaming). It writes
  the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_parts.py`. It is an independent re-derivation
  (raw zlib, byte split, `struct '<Q'`) that must match byte for byte. It also
  re-checks the policy, the index, the stats, stray files and the manifest
  totals, and rejects constant or degenerate samples.
- All per-part pins (bytes, sha256, md5) are in `scripts/inputs.sh`.

## Risks

Downstream already holds monotone u64 timestamp families such as crossref,
gharchive and binance, so the Strict v2 gate may call this a clone (WEAK). The
values here are unscaled 1 µs ticks with bursty gaps (median ≈ 10 µs) and
pauses of seconds to minutes. The recipe does not delta-code or rescale them to
dodge the gate.
