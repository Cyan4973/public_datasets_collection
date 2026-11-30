# Alibaba EBS 2020 block I/O request offsets uint64 development

## Outcome

Accepted `alibaba_ebs2020_block_io_offsets_u64`, the first block-storage I/O
trace family in the corpus. Each sample is one Alibaba Cloud Elastic Block
Service ultra-disk virtual disk's sequence of request byte offsets, in arrival
order, over a pinned leading time window of the January 2020 production trace.

No local or downstream family holds storage access traces or address streams.
The nearest systems material is cloud utilisation telemetry
(`azure_vm2019_cpu_utilization_readings_f64`,
`google_clusterdata2011_task_usage_f32`), which measures load, not device
positions. Measured breadth is OK: the nearest family is
`loc_numeric_shelf_id_u64`, at feature distance 0.1179 and compression loss
0.2179.

## Source and rights

- Upstream: alibaba/block-traces (1000 randomly sampled ultra-disk virtual
  disks, Beijing EBS cluster, every I/O in January 2020). Citation: J. Li,
  Q. Wang, P. P. C. Lee, C. Shi, IEEE IISWC 2020.
- License: CC BY 4.0. The README says: "The trace data and document are
  licensed under [CC-4.0](https://creativecommons.org/licenses/by/4.0/)". The
  cacheMon/cache_dataset mirror README also licenses its collection under
  CC BY 4.0 and lists `2020_alibabaBlock`.
- Access: the official OSS link is behind a survey, so the recipe uses the
  anonymous public cacheMon S3 object
  `cache_dataset_txt/2020_alibabaBlock/alibabaBlock2020.csv.zst`. It is
  150,421,221,737 bytes, ETag `"f3e7bc83ebc8577e8deb21fb998cfb80-8966"`, and
  one zstd frame of the whole `io_traces.csv`.
- Mirror identity: the schema matches the upstream README, and the README's
  example offset `126703644672` is the second value of device 0.
- Pins: bytes 0–209,715,199 (200 MiB).
  - First-4-MiB sha256 `189ce8a4…d601`.
  - Full-prefix sha256
    `3f475f34df0c4c16ef0c37819d1f462f6fdf3726c32606170ea5a8199a940afc`.
  - First row `0,R,126703661056,4096,1577808000000046`.

## Shape and conversion

- The natural record is one virtual disk's request stream inside the window
  [T0, T0 + M min), where T0 = 2020-01-01 00:00 UTC+8. M is the number of
  whole minutes fully covered by the decoded prefix.
- Decoding: `zstd -dc` ends with only the expected "premature end" error, and
  the 35-byte partial last line is dropped.
- Row checks: each row must match `device_id(0-999),R|W,offset,length>0,16-digit µs timestamp`.
  Timestamps must not decrease.
- The decimal `offset` (documented uint64 bytes) is stored unchanged as
  little-endian uint64.
- Reads and writes stay interleaved because they share one address space.
- Opcode, length and timestamp are not emitted.
- Devices with fewer than 1,000 offsets in the window are dropped.

## Accepted output

- Decoded complete lines: 28,781,521 (1,153,040,349 bytes, text sha256
  `738d0323…ff26e`), with 0 malformed rows
- Last complete timestamp: T0 + 75 min 59 s, so M = 75
- Rows in the window: 28,509,514; 272,007 rows after the window dropped
- Devices active in the window: 804; kept 717; 87 dropped below 1,000
  offsets; 0 constant
- Primary values: 28,451,328 (4,865,488 reads, 23,585,840 writes)
- Primary bytes: 227,610,624
- Values per sample: minimum 1,000, median 7,758, maximum 1,668,201
- Offsets: all multiples of 512; 2,206,427 (7.8%) are not multiples of 4096;
  range 0 to 5,103,371,649,024 (43 bits)

Limitations:
- The window is just after midnight on New Year's Day 2020, not a month-wide
  sample.
- About 83% of requests are writes.
- Per-disk ranges depend on disk capacity; `device_size.csv` is not in the
  mirror.

## Judge checks

- `gate.py staging/alibaba_ebs2020_block_io_offsets_u64`: PASS, no warnings.
- `verify.sh` re-run by the judge: exit 0 in 41 s. It re-decodes the prefix
  twice with an independent split/isdigit parser and matches all 717 samples
  byte for byte. It also checks the full-prefix sha256 against the manifest.
- `build.sh` reads only the local prefix; there is no network code in
  `build.sh` or the scripts.
- Byte inspection of all 717 samples with `struct '<Q'`:
  - counts, min and max match the index
  - bit lengths 34–43 (median 35), so uint64 is the honest width (32 bits
    cannot hold any sample)
  - 0 values not 512-aligned
  - 717 unique sha256 and no duplicate 100-value prefixes
  - no similar-sized device pair overlaps above 0.3 Jaccard; devices 7 and 40
    look alike statistically but share only 5.6% of offsets
  - delta medians: 24% small forward steps up to 128 KiB, 33% backward seeks
  - most-repeated value per sample: median 2.0%, maximum 34.9% (device 79,
    hot blocks)
- License text read in both fetched READMEs; no credentials in any script; no
  personal data.
- `novelty.py`:
  - URL and term checks hit only this staging recipe and unrelated EBSD
    families.
  - type, instrument and archive checks: 0 matches each.
  - the vocabulary has no storage or address-stream type.
  - downstream listings have no block-trace family.
