# Google Workload Traces v2 (bravo.a): per-thread data-access virtual addresses, uint64

One primary series: for each of 60 threads of Google's published data-centre
workload trace `bravo.a`, the program-order sequence of data load and store
virtual addresses (`trace_entry_t.addr` of `TRACE_TYPE_READ` / `TRACE_TYPE_WRITE`
records), stored as raw little-endian `uint64`.

## Source

- Bucket: `gs://external-traces-v2`, read anonymously at
  `https://storage.googleapis.com/external-traces-v2/` (listing:
  `https://storage.googleapis.com/storage/v1/b/external-traces-v2/o`).
- Project page: https://dynamorio.org/google_workload_traces.html
- `README.txt` (pinned): traces are captured with DynamoRIO drmemtrace in the
  format of https://dynamorio.org/sec_drcachesim_format.html. "While memory
  accesses are left unchanged compared to the original trace, instructions
  follow the DR_ISA_REGDEPS synthetic ISA."
- Layout: `<workload>/trace/<uuid>.<tid>.memtrace.zip`, one zip per traced
  thread. Each zip holds `chunk.0000`, `chunk.0001`, ... members of packed
  `trace_entry_t` records. bravo.a has 1,680 thread zips (uuid
  `13435184852517132636`), from 0 B to 3.6 GB, median about 3 MB.

## License and attribution

`LICENSE.txt` at the bucket root is the only license file for the traces. It is
BSD-3-Clause:

> Copyright (c) 2025 Google LLC.
> All other rights reserved.
>
> Redistribution and use in source and binary forms, with or without
> modification, are permitted provided that the following conditions are met: ...

Redistributions must keep the copyright notice above, the three conditions and
the disclaimer. Google LLC's name may not be used to endorse derived products.
`download.sh` fetches and pins `LICENSE.txt` (1,477 B, MD5
`ed95029407f28130a515dc4cf5cc9d28`) next to the traces. Citation: the
`Google_Workload_Traces_Version_2` BibTeX entry in `README.txt`.

Caveat: the BSD wording speaks of "source and binary forms". It is still the
license Google attached to this bucket of trace data. The DynamoRIO page does
not restate a license.

## Selection (bounded subset)

The full workload is about 88.6 GB, so the recipe pins a deterministic subset:

1. List `bravo.a/` and keep the `*.memtrace.zip` thread objects (1,680).
2. Keep compressed sizes in `[4,000,000, 8,000,000)` bytes (106 threads). This
   band avoids the many near-empty threads and the multi-GB ones.
3. Sort by numeric thread id and take index `floor(j * 106 / 60)` for
   `j = 0..59`.

Result: 60 threads, 352,080,468 compressed bytes. `sources.tsv` pins each
object's name, size and MD5 (from the GCS `md5Hash`). `discover.sh` re-lists
the bucket and checks that the rule still reproduces `sources.tsv`.

## Record format and conversion

From `clients/drcachesim/common/trace_entry.h` (DynamoRIO), the struct is
packed:

```
struct _trace_entry_t { unsigned short type; unsigned short size; addr_t addr; };  // '<HHQ', 12 bytes
```

The `trace_type_t` values that matter here: `READ = 0`, `WRITE = 1`,
prefetches `2..9`, `INSTR = 10`, branch types `11..16`, `THREAD = 22`,
`PID = 24`, `HEADER = 25`, `FOOTER = 26`, `MARKER = 28`, `ENCODING = 47`,
`INSTR_TAKEN_JUMP = 48`, `INSTR_UNTAKEN_JUMP = 49`. The header record carries
trace version 6.

Per thread:

- Inflate the `chunk.NNNN` members in numeric order. Numbering must be
  contiguous from 0000, and any non-chunk member is ignored.
- Parse consecutive 12-byte records. Each member's size must be a multiple of
  12.
- Append `addr` whenever `type` is 0 or 1, giving one `uint64` sample per
  thread.

Everything else is dropped:
- instruction PCs (types 10-17, 48, 49)
- REGDEPS encoding bytes (47)
- marker values (28)
- prefetch and flush records
- thread, pid, header and footer records

A probe of one 1.19 MB bravo.a thread gave 728,688 records:
- types: 10: 414k, 0: 115k, 49: 81k, 1: 57k, 48: 23k, 47: 21k, 28: 7k
- 172,702 data addresses, with read share 0.67 and no zeros
- address range 0x4ebced676dc0 to 0x7f0bdfe065bc, with top-16-bit prefixes
  0x7f, 0x53, 0x56 and 0x4e
- about 85% of addresses 8-byte aligned

## Realized output

- 60 samples, 50,564,170 addresses, 404,513,360 bytes (from 352 MB of
  compressed downloads).
- Sample sizes run from 3,260,512 to 21,503,176 bytes (407,564 to 2,687,897
  addresses); the median is about 751k addresses.
- Read share 0.676. No zero addresses and none at or above 2^47 in any sample.
- About 88% of addresses are 8-byte aligned (measured on every sixth sample).
  The top bits fall in four regions: 0x7f.. (stack and high mmap, about half),
  0x53.., 0x56.. and 0x4e... A few threads also touch 0x302...

## Scripts

- `download.sh` fetches and checks the bucket documents (`LICENSE.txt`,
  `README.txt`, `CHANGELOG.txt`; size, MD5 and key phrases), then the 60 zips
  (curl `-C -` resumable, stall-based abort). For each zip it checks size, MD5
  and `gwt_trace.py validate`:
  - member CRCs
  - contiguous chunk numbering
  - 12-byte multiples
  - first record HEADER, then THREAD with tid equal to the filename tid
  - last record FOOTER
- `build.sh` decodes with `zipfile` + `struct.iter_unpack`. It writes
  `samples/<id>/bravo_a_thread_data_access_vaddr_u64/bravo_a_tid<tid>.u64.bin`
  and `index/<id>/samples.jsonl`, which carries the standard fields plus
  `sha256`, `min`, `max`, `source_object`, `thread_id`, `read_count` and
  `write_count`. It also writes `filtered/<id>/ingest_stats.json`, with
  per-type record counts per thread.
- `verify.sh` re-checks each source MD5, then re-decodes with an independent
  path: its own ZIP central-directory reader, raw `zlib` inflate with CRC
  check, and strided `memoryview` casts of the type and address words. It
  compares every sample byte for byte and rejects:
  - constant or degenerate samples
  - more than 1% zero addresses
  - more than 0.1% addresses at or above 2^47
  - samples with no reads or no writes
  - duplicate payloads
  - index or count mismatches

  It also reports the overall read/write share.
- Pure standard-library Python. Logs go to `$DATA_DIR/logs/<id>/`.

## Notes and risks

- Addresses are positions in a linear address space, not opaque IDs. Order,
  differences (strides) and region structure carry the information, which is
  what cache and prefetch studies model. Instruction encodings are excluded,
  so no bytecode enters the payload.
- Homogeneity: one workload, one capture tool, one quantity (data virtual
  address in bytes). Other workloads in the bucket (arizona, charlie, delta,
  ...) are separate programs and are deliberately not mixed in.
- Thread sizes in the chosen band vary several-fold in record count, so sample
  sizes vary too. They are natural records, never sharded or concatenated.
