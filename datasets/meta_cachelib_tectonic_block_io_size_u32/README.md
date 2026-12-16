# Meta CacheLib storage/202312 block-storage request size (io_size) uint32

This recipe collects the per-request I/O size in bytes from Meta's public
CacheLib workload trace `storage/202312`. The trace was captured over 5
consecutive days (2023-12-14..18 UTC) from a production block-storage
cluster of 3,000 hosts, sampled at 1/4000. Each row is one sampled chunk
request: `getChunkData.*` reads and `putChunk.*` writes. `io_size` is its
byte count. The values lie on a chunk / 4 KiB lattice. 8,388,608 (the
8 MiB chunk cap) is the mode of every sample, at 18.7%–31.1% of values
per sample, followed by
1 MiB, 2 MiB and 2,093,056, plus a long tail of arbitrary sizes from tens
of bytes up to ~9.5 MB. About 92% of values exceed 65535.

License: the CacheBench user guide says that "These traces are licensed
under the same license as CacheLib", which is Apache-2.0. `download.sh`
re-checks both the guide sentence and the LICENSE text on every run.

## Scope and sample boundaries

Each daily CSV is 1.55–1.71 GB (8.15 GB in total), sorted by `op_time`
(epoch seconds), at roughly 120 bytes and 75–190 rows per second. Taking
every row would cost about 8 GB of download for ~270 MB of uint32. The
recipe therefore pins **60 half-hour UTC clock windows**: twelve per day,
starting every two hours at 00:00, 02:00, 04:00, ..., 22:00, on all 5 days.
That spreads the samples over the daily cycle and over the week. Each
window is one natural record of the trace (every row with
`t_start <= op_time < t_start + 1800`) and holds about 230k–330k requests.
The window downloads total 2,020,889,712 bytes, and the output is
16,879,662 uint32 values (67,518,648 bytes; realized build 2026-12-16, 0 dropped rows;
229,018–337,119 values per window).

`discover.py` resolved the byte offsets in `scripts/windows.tsv` by
bisection on `op_time`, using 64 KiB range GETs only. Separately resolved
hourly boundaries for hours 00..22 of all 5 files (115 hours) were exactly
contiguous. The 60-window table (start hours 0,2,...,22) reproduces the
original 30 rows of the earlier 4-hourly table byte-identically, and every
window ends before the next one starts.
`download.sh` fetches `[start_byte-512, end_byte+11)` of each window. The
guard bytes let download, build and verify prove three things: the window
starts at a row boundary, the previous row is earlier than `t_start`, and
the next row is at or after `t_end`.

The S3 objects have no published checksum, and their multipart ETags cannot
validate a byte range. Instead, every range GET sends `If-Match` with the
pinned ETag, so a changed object fails with HTTP 412. The anonymous bucket
listing is also re-checked against the pinned sizes and ETags.

## Series

Only `io_size` is emitted, as series `io_size_u32`. Reads and writes stay
interleaved in native file order because they share the unit and the
lattice. The other columns are left out:

- `io_offset`: a different quantity, not a degenerate one. It holds
  chunk-relative offsets on the 4 KiB lattice. In block_traces_3
  2023-12-16 12:00, 62% of rows are 0 and 38% are nonzero.
- `block_id_size`: 40 in every probed row.
- `op_count`: a count.
- `block_id`, `user_name`, `user_namespace`, `host_name`, `rs_shard_id`:
  hashed identifiers.

Run from the repository root:

```bash
bash staging/meta_cachelib_tectonic_block_io_size_u32/download.sh
bash staging/meta_cachelib_tectonic_block_io_size_u32/build.sh
bash staging/meta_cachelib_tectonic_block_io_size_u32/verify.sh
```

Outputs:

- samples: `.data/samples/meta_cachelib_tectonic_block_io_size_u32/io_size_u32/block_traces_<k>_<YYYYMMDD>T<HHMM>Z.u32`
- index: `.data/index/meta_cachelib_tectonic_block_io_size_u32/samples.jsonl`
- logs: `.data/logs/meta_cachelib_tectonic_block_io_size_u32/`

## Novelty

The source is new: no recipe, registry entry or ledger row uses the
`cachelib-workload-sharing` bucket. The nearest local families are:

- `alibaba_ebs2020_block_io_offsets_u64`: block-I/O offsets from a
  different cloud, at a different width.
- `azure_functions_blob2020_blob_bytes_u32`: arbitrary blob object sizes,
  without this chunk lattice.

A Strict v2 byte-level collision with a heavy-spike u32 size family is
still possible, and is left to the gate.
