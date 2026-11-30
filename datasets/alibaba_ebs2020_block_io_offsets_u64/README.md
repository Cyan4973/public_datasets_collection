# Alibaba Cloud EBS 2020 Block I/O Request Offsets (uint64)

Per-request byte offsets from Alibaba's production block-storage trace. The
source is 1000 randomly sampled ultra-disk virtual disks from an Elastic
Block Service cluster in Beijing, with every I/O recorded during January 2020.
The recipe keeps the `offset` column (a documented `uint64`, in bytes) for the
leading whole minutes of the trace, starting 2020-01-01 00:00:00 UTC+8. It
emits one little-endian uint64 sample per virtual disk, with offsets in arrival
order.

## Source and license

- Documentation and license: <https://github.com/alibaba/block-traces>. Its
  README says: "The trace data and document are licensed under
  [CC-4.0](https://creativecommons.org/licenses/by/4.0/)" (CC BY 4.0).
- Data: the official Alibaba OSS link is gated behind a survey, so the recipe
  uses the public anonymous cacheMon mirror (`cache-datasets` S3 bucket). The
  key is `cache_dataset_txt/2020_alibabaBlock/alibabaBlock2020.csv.zst`:
  150,421,221,737 bytes, ETag `"f3e7bc83ebc8577e8deb21fb998cfb80-8966"`,
  last modified 2025-07-31. It is one zstd frame holding the whole
  `io_traces.csv` (frame content size 805,827,648,401 bytes, window log 27).
  The cacheMon README licenses the collection under CC BY 4.0.
- Citation: J. Li, Q. Wang, P. P. C. Lee, C. Shi, "An In-Depth Analysis of
  Cloud Block Storage Workloads in Large-Scale Production", IEEE IISWC 2020.

Row schema (`io_traces.csv`): `device_id` (uint32, re-mapped to 0-999),
`opcode` (`R`/`W`), `offset` (uint64 bytes), `length` (uint32 bytes),
`timestamp` (uint64 µs since the Unix epoch, time of receipt by the server).
The file is sorted by timestamp.

The mirror also publishes per-device `oracleGeneral` binaries. They are not
used: their `obj_id` is a libCacheSim-derived identifier, not the documented
offset, and their timestamps are in seconds.

## Bounded subset

The full object is 150 GB, so `download.sh` fetches only bytes
`0..209715199` (200 MiB). It uses explicit `Range` requests with `If-Match` on
the pinned ETag, resumes by computing the next range from the size of the
`.part` file, and applies stall limits but no total-time limit. Pins:

- prefix length 209,715,200 bytes
- sha256 of the first 4 MiB:
  `189ce8a43861ef044b01c351b2e4bd6403fb3beb42361773ea8677956861d601`
- first decoded row: `0,R,126703661056,4096,1577808000000046`
- full-prefix sha256
  `3f475f34df0c4c16ef0c37819d1f462f6fdf3726c32606170ea5a8199a940afc`,
  recorded in `manifest.toml` and checked by `verify.sh`

`download.sh` also decodes the whole prefix. It accepts only zstd's expected
"premature end" error and checks that the first 2000 rows and the rows at the
tail parse.

Probe (first 4 MiB): 586,768 rows covering 63.8 s, 798 active devices, no
malformed rows, monotone timestamps. All offsets are multiples of 512 and about
93% are multiples of 4096. The maximum offset seen was 4.41e12 (43 bits). The
realized prefix covers 76 minutes (see Realized scope).

## Build

`build.sh` (local files only) runs `scripts/build_ebs.py`:

1. Stream `zstd -dc` over the prefix. Accept only the truncation error and
   drop the final partial line.
2. Validate every row against
   `device_id(0-999),R|W,offset(<2^64),length(>0),16-digit timestamp`.
   Malformed rows are dropped and counted; more than 1e-4 of all rows is fatal.
3. Require non-decreasing timestamps, with the first one within 1 s of
   T0 = 1577808000000000 µs (2020-01-01T00:00:00+08:00).
4. Window = [T0, T0 + M min), where M = floor((last complete timestamp − T0)
   / 60 s). Every minute in the window is fully contained in the prefix.
5. For each device_id, collect its offsets in that window in file order,
   keeping reads and writes interleaved because they address the same space.
   Devices with fewer than 1,000 offsets, or only one distinct offset, are
   not emitted.
6. Write `samples/<id>/ebs_request_offset_u64/device_NNN.bin` (raw LE uint64)
   and `index/<id>/samples.jsonl`. Each index row carries device_id,
   read/write counts, distinct count, alignment counts, the stored min/max and
   a sha256. `filtered/<id>/ingest_stats.json` records the decode outcome, the
   decoded line count and text sha256, M, and the kept and dropped device
   counts.

Only `offset` is emitted. Opcode, length and timestamp are not written, so
nothing auxiliary counts toward acceptance.

## Verify

`scripts/verify_ebs.py` checks the prefix size, the first-4-MiB sha256 and
(when pinned) the full sha256. It decodes the prefix twice with a separate
`split`/`isdigit` parser: pass 1 finds the window end, pass 2 rebuilds every
device stream. It then requires:

- every sample file to match the rebuilt stream byte for byte
- the index fields, the set of devices, and the row and reject accounting to
  agree with the build stats
- no constant samples and no unindexed files
- floors met: ≥10,000 values, median ≥1,000, ≤1 GB
- the manifest `sample_count` and `total_size_bytes` to equal the realized
  output

## Realized scope

From the build of the pinned prefix (`ingest_stats.json`):

- full-prefix sha256
  `3f475f34df0c4c16ef0c37819d1f462f6fdf3726c32606170ea5a8199a940afc`;
  decoded 28,781,521 complete lines (1,153,040,349 bytes, text sha256
  `738d0323…ff26e`), 35-byte partial tail dropped, 0 malformed rows
- last complete timestamp 1577812559016369 µs (75 min 59 s after T0), so
  M = 75: window 2020-01-01 00:00:00 to 01:15:00 UTC+8
- 28,509,514 rows in the window (272,007 rows after it dropped); 804 devices
  active in the window
- kept 717 devices (87 below the 1,000-offset floor, 0 constant):
  28,451,328 offsets (4,865,488 reads, 23,585,840 writes), 227,610,624 bytes
- values per device: min 1,000, median 7,758, max 1,668,201
- all kept offsets are multiples of 512; 2,206,427 (7.8%) are not multiples
  of 4096. Global range 0 to 5,103,371,649,024 (about 4.6 TiB, 43 bits)

## Notes and risks

- An offset is a position on a linear device address space. It has magnitude
  and ordering (sequential runs, strides, locality); it is not an opaque ID.
- The window is the first M minutes after midnight, New Year's Day 2020
  (UTC+8), not a month-wide sample. Per-device magnitudes depend on disk
  capacity; `device_size.csv` is not in the mirror.
