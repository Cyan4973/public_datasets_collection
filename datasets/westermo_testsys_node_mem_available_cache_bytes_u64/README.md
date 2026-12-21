# Westermo test system performance data set: host memory gauges (uint64)

Source: [westermo/test-system-performance-dataset](https://github.com/westermo/test-system-performance-dataset)
(P E Strandberg and Y Marklund, Westermo Network Technologies AB, 2023), CC BY 4.0.

The data set is 19 CSV files, one for each Ubuntu server that drives a Westermo
nightly hardware-in-the-loop test system. The values are Prometheus
node_exporter metrics, exported through Grafana, with one row every 30 s for
about 30 days (about 86k rows per file). This recipe emits two memory gauges
as raw little-endian `uint64` byte counts, one sample per server:

| series | source column | meaning |
|---|---|---|
| `mem_available_bytes_u64` | `sys-mem-available` | /proc/meminfo MemAvailable, bytes |
| `mem_cache_bytes_u64` | `sys-mem-cache` | /proc/meminfo Cached (page cache), bytes |

Values are exact multiples of 4096 (checked) and range from 4.6e8 to 3.3e10
bytes (host RAM is 6, 8, 16 or 32 GiB). MemAvailable exceeds 2^32 on all 19
hosts (on 17 of them for the whole month), and the page cache exceeds it on 18
hosts. 64-bit is therefore the native integer width.
The two series follow different regimes. MemAvailable changes at almost every
scrape. The page cache holds for runs and then moves in jumps during nightly
test I/O. In the full build, the share of zero deltas per host is 35-96% for
the cache (median about 45%; system-6 is 96%) and 0.1-6.5% for MemAvailable.

## Pinning

- Commit `47e0ccdc10c30e86327d6eb828ed48d164469fd4` (2023-11-24, HEAD of `main`)
  on `raw.githubusercontent.com`.
- `resources.tsv` lists, for each file, its size and its git blob SHA-1 (the
  object id in the commit's tree, resolved from a blobless clone) and its
  SHA-256 (from the first download). Both are checked by `download.sh`,
  `build.sh` and `verify.sh`.
- Header check: 24 columns, or 23 columns without `sys-thermal` for systems 8,
  11 and 17. Columns are located by name.

## Processing policy (same in build and verify)

- Rows with `server-up` empty or `<= 0` are dropped and counted (the README
  says "values above 0 indicates that the server is available"). The per-file
  `server-up` histogram is recorded in `filtered/<id>/ingest_stats.json`.
- Empty cells are dropped for that series only, and counted.
- Fatal errors: cell text that is not pure digits (so no `float()` on `.` or
  `e`), a value not divisible by 4096, a value above that row's
  `sys-mem-total`, a `sys-mem-total` change that is not a step of at most
  1 MiB right after a timestamp gap, and decreasing timestamps. The
  near-constant total and the bound also check that the "obfuscation" did
  not rescale the memory values.
- Observed: `sys-mem-total` is constant in 17 files. In system-11 (+4096) and
  system-14 (-4096) it moves by one page, and in both files the move comes
  right after a 600 s gap at t of about 2.28e6 s, which looks like a reboot. Both
  changes are recorded as `mem_total_changes` in the index.
- `server-up` is 2 on almost every row, 1 on a few rows, and 1 on every row of
  system-14. No row has `server-up` empty or <= 0, so no rows are dropped, and
  no cells are empty. A `!= 2` rule would have discarded system-14 entirely.
- Duplicate timestamps, gaps (multiples of 30 s) and irregular steps are
  counted in the index. Nothing is interpolated or removed.
- Each sample must have at least 1,000 values and 100 distinct values.

`verify.sh` re-derives every sample with a separate csv-module parser and
compares sample bytes, index rows, ingest stats and manifest counts.
`scripts/selftest.py` runs both parsers on synthetic CSVs: both header
variants, the drop rules, and every fatal case.

## Excluded on purpose

- `sys-mem-free` and `sys-mem-buffered` (free is roughly available minus cache
  and buffers, a near-linear sibling), `sys-mem-total` and
  `sys-mem-swap-total` (constants), swap free, and the float load, CPU, disk
  and rate columns. They are not added to inflate volume.

## Scope

All 19 servers of the release (the full population). Realized output: 2 series x 19
samples x 1,640,857 values per series (85,749-86,401 per server), 13,126,856
bytes per series, 26,253,712 bytes in total.
