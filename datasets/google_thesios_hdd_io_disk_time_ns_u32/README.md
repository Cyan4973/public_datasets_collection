# google_thesios_hdd_io_disk_time_ns_u32

One uint32 series from **Google Thesios** I/O traces (ASPLOS'24, CC BY 4.0).
Each trace covers one Google distributed-storage server with a single HDD
attached. This recipe uses the two 16 TB HDD clusters, `cluster1_16TB` and
`cluster2_16TB`.

| series | quantity | rows kept | unit |
| --- | --- | --- | --- |
| `file_offset_u32` | request byte offset within the local file (`file_offset`) | every request | bytes |

**The dataset_id is historical.** The recipe first also emitted
`disk_time_ns_u32`, the measured HDD read time. It was dropped because
Strict v2 measured it as a clone of an existing corpus family: near-iid,
heavy-tailed millisecond noise. Only `file_offset` remains.

The bucket README lists `file_offset` under **collected fields**, so it was
recorded on production servers. The synthesized fields
`simulated_disk_start_time` and `simulated_latency` are never used. The size
columns are not emitted either, because they overlap with
`meta_cachelib_tectonic_block_io_size_u32`.

Measured over all 62 samples (7,620,453 values):
- 9.34% of values are zero (requests at the start of a file)
- 18.4% equal the preceding value
- 28.1% are nonzero multiples of 1,050,624 B, a 1 MiB + 2 KiB chunk lattice
- 39.3% are 4 KiB-aligned (zeros included)
- 89.8% are above 65535 and 0.52% are above 2^24
- the maximum is 267,909,120

## Source and scope

- Bucket: `gs://thesios-io-traces`, read anonymously through
  `https://storage.googleapis.com/` (NEARLINE storage class). It holds 3
  clusters × 61 days (2024-01-15..2024-03-15) × 100 CSV shards per day. Each
  shard is a time-contiguous slice of about 14 minutes of one day trace, with
  rows in `start_time` order.
- Selection, pinned in `scripts/shards.tsv` and resolved by `discover.sh` from
  the JSON listing:
  - every other day: 2024-01-15 + 2k, for k = 0..30 (31 days)
  - both 16 TB clusters
  - shard `10 + 20*(k mod 5)`, which rotates through about 02h, 07h, 12h, 17h
    and 22h UTC so the samples cover the diurnal cycle
  - in total, 62 whole shards (1,908,272,966 bytes)
- `cluster3_18TB` is excluded because it uses a different disk type.
- Each object is pinned by GCS generation (the download sends
  `x-goog-if-generation-match`), size, and md5Hash.
- Whole shards only. No shard is byte-range-cut, and nothing is concatenated
  across shards.

## Conversion

- `file_offset` is a decimal integer and is stored unchanged. Every row is
  kept: reads and writes, cache hits and misses.
- Any value above 2^32-1 is fatal.
- Output is raw little-endian uint32 with one file per shard, in upstream row
  (arrival) order: `samples/<id>/file_offset_u32/<cluster>_<yyyymmdd>_<shard>.u32`.
- Input-integrity check (not emitted): the build still parses `disk_time`
  exactly to integer ns. It requires that a nonzero value coincides with
  `op_type=READ, cache_hit=0`; a mismatch on more than 0.01% of rows is fatal
  (realized: 0). The build also deletes any stale `disk_time_ns_u32/` sample
  directory.

## Scripts

- `discover.sh <scratch> <tsv>`: authoring-time resolution of
  `scripts/shards.tsv`. It is not part of the pipeline.
- `download.sh`:
  - fetches README.md and LICENSE and content-checks them: the CC-BY notice,
    the CC BY 4.0 legal title, and `file_offset` (and `disk_time`) listed
    among the collected fields
  - fetches the 62 shards with resumable curl (`-C -`, stall detection)
  - validates each shard with `scripts/check_shard.py`: size, md5, exact
    17-column header, and row structure
- `build.sh`: re-runs the shard checks offline, then runs
  `scripts/build_samples.py`, which uses csv.reader and exact integer
  arithmetic.
- `verify.sh`: runs `scripts/verify_samples.py`, which re-derives every
  sample independently (bytes split on `,`, `struct '<I'`).
  It checks:
  - byte equality with the built samples
  - index fields
  - per sample: at least 1,000 values, at least 256 distinct values, mode
    share at most 0.5, and at least one value above 65535
  - no stray files or sample directories (a leftover `disk_time_ns_u32/`
    fails)
  - the manifest declares exactly the `file_offset_u32` series
  - repository floors
  - manifest totals

Logs: `$DATA_DIR/logs/google_thesios_hdd_io_disk_time_ns_u32/`.

## Volume

- **Download:** about 1.91 GB.
- **Per shard:**
  - cluster2 shards have about 105k rows
  - cluster1 shards have about 150k rows
- **Primary output (realized build):** `file_offset_u32`, 62 samples,
  7,620,453 values, 30,481,812 bytes (77,424-177,222 values per shard; range
  0-267,909,120)

## License and citation

CC BY 4.0, as stated in the bucket `README.md` ("This work is licensed under
the Creative Commons Attribution 4.0 International License") and backed by the
legal text in the bucket `LICENSE`. Cite:

Phothilimthana, Kadekodi, Ghodrati, Moon and Maas, *Thesios: Synthesizing
Accurate Counterfactual I/O Traces from I/O Samples*, ASPLOS '24,
doi:10.1145/3620666.3651337.

## Caveats

- Thesios day traces are *synthesized* by combining down-sampled real I/O
  samples from many disks into one representative single-disk trace. The
  emitted fields are per-request collected values, but their sequence in a
  shard is the synthesized interleaving, not one physical disk's actual
  history.
- `disk_time_ns_u32` was dropped after Strict v2 measured it as a clone of
  an existing family. It is not kept as an auxiliary series either.
- About 1.91 GB of download yields 30.5 MB of output. The CSVs carry 17
  columns, and only one is emitted.
