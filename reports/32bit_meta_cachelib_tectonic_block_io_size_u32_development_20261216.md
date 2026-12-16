# Meta CacheLib storage/202312 block-storage request size (io_size) uint32 development

## Outcome

Accepted `meta_cachelib_tectonic_block_io_size_u32`: per-request I/O size in bytes from Meta's public CacheLib workload trace `storage/202312`. The trace covers 5 consecutive days (2023-12-14..18 UTC) of a production block-storage cluster of 3,000 hosts, sampled at 1/4000. Each row is one getChunkData read or putChunk write against the chunk service. `io_size` is its byte count, stored natively as uint32.

This is the first block-I/O request-size family in the corpus. The nearest accepted families measure other quantities:
- `alibaba_ebs2020_block_io_offsets_u64`: block offsets from another cloud, at 64-bit;
- `azure_functions_blob2020_blob_bytes_u32`: arbitrary object sizes, without the 4 KiB / chunk lattice.

The recipe was accepted after one repair cycle, which scaled it from 30 to 60 windows and corrected two descriptive claims (io_offset is a different quantity, not degenerate; the 8 MiB mode share is 18.7–31.1%).

## Source and rights

- Source: Meta-operated anonymous S3 bucket `cachelib-workload-sharing`, `pub/storage/202312/block_traces_1..5.csv` (1,554,951,754 to 1,709,693,765 bytes each), objects last modified 2023-12-20.
- Pinning: there are no published checksums. The multipart S3 ETags are pinned, and every range GET carries `If-Match`. The bucket listing is re-checked against the pinned size and ETag of each object. `config_storage.json` is MD5-checked; it is a block-replay config and is not used by the build.
- License: Apache-2.0. The CacheLib CacheBench guide (`Cachebench_FB_HW_eval.md`) says "Meta is sharing anonymized traces captured from large scale production cache services. These traces are licensed under the same license as CacheLib." Its "List of traces" in the same section describes `storage/202312`. The CacheLib LICENSE is the Apache License, Version 2.0. `download.sh` re-fetches both texts on every run and fails if either sentence disappears.
- Safety: the publisher already hashed all identifiers. Only `io_size` is emitted.

## Shape and conversion

- Each daily CSV is sorted by `op_time` (epoch seconds). The natural record is one 30-minute UTC clock window holding every trace row with `t_start <= op_time < t_start + 1800`, in native file order, reads and writes interleaved.
- There are 60 windows: twelve per day, starting at 00:00, 02:00, ..., 22:00 UTC, on all 5 days.
- `discover.py` resolved the byte offsets once, by bisection with small range GETs, and pinned them in `scripts/windows.tsv`.
- `download.sh` fetches `[start-512, end+11)` for each window. The guard bytes prove a clean row boundary, that the previous row is before the window and that the next row is at or after its end.
- Conversion: CSV column 4 (`io_size`) is converted to int and written as raw little-endian uint32 with no transform.
- Excluded columns:
  - `io_offset` is a different quantity (chunk-relative offsets);
  - `block_id_size` is constant (40);
  - `op_count` is a count;
  - the remaining columns are hashed identifiers.

## Accepted output

- Primary series: `io_size_u32` (uint32, little-endian, native_numeric)
- Samples: 60
- Values: 16,879,662
- Bytes: 67,518,648
- Values per sample: minimum 229,018, median 279,887.5, maximum 337,119
- Value range: 1..9,542,234; the top byte is 0 in every value
- Values > 65535: 91.97% overall (88.6–93.6% per sample)
- 4 KiB-aligned values: 72.8%
- Mode: 8,388,608 (8 MiB chunk cap) in every sample, at 18.7–31.1% of values
- Distinct values per sample: 44,817–71,716
- Row types: getChunkData 10,696,524 rows; putChunk 6,183,138 rows; 0 other rows
- Dropped rows: 0; zero values: 0; op_time decreases: 0
- Download: 60 window ranges totalling 2,020,889,712 bytes, plus about 50 KB of headers and license evidence
- Aggregate SHA-256 of the samples concatenated in sorted path order: `f72497e111eb4cf6f269d7b00fd0ae4a936816da4802e28e2a978476843f2c0f`
- Strict v2 verdict: OK
  - best_bf 2.79 (top op `zl.tokenize_numeric_sorted`);
  - production gap −6.28%;
  - nearest neighbor `tr_train:wine_ph` at fdist 0.214 (d_bf 0.57, c_top3 0.67);
  - no clone, sibling, fill or interleave flags.

## Judge checks

- `python3 tools/autocollect/gate.py staging/meta_cachelib_tectonic_block_io_size_u32`: PASS, no warnings.
- `bash staging/.../verify.sh`, re-run by me: `verify_ok samples=60 total_size_bytes=67518648 values=16879662`. It re-derives each sample with a separate csv.reader / struct parser and checks byte equality.
- build.sh and its Python helpers contain no network calls. download.sh is curl-only and pins ETags with If-Match.
- I parsed 3 windows (days 1, 3 and 5) with my own positional parser from `/tmp/autocollect/`; all matched the `.u32` files byte for byte.
- I computed per-sample statistics over all 60 samples myself (range, top byte, 4 KiB alignment, mode share, distinct count, entropy, unique sha256). There are no degenerate or duplicate samples, and the width is honest: the values are a 24-bit quantity in u32, with bit lengths 21–24 holding 77% of values.
- `windows.tsv` has 60 rows with no overlap inside any file, and its byte sum equals the manifest's `trace_windows` size_bytes.
- I read the downloaded `Cachebench_FB_HW_eval.md` (lines 120–172) and `LICENSE` myself. The Apache-2.0 grant sentence and the storage/202312 listing are in the same section.
- I grepped every script for credentials or auth headers: none.
- novelty.py:
  - URL and term search: only the candidate's own staging recipe and ledger row match;
  - `--type/--instrument/--archive`: 0, 0 and 0 families;
  - vocabulary: the only nearby entries are block_io_request_offsets (u64) and storage_object_access_size (Azure blob bytes).
  - novelty.py crashes with `Invalid IPv6 URL` while scanning some other recipe's URL; I ran it through a wrapper in `/tmp` that tolerates the bad URL. The tool needs a fix outside this recipe.
- Volume: the driver's 2,055,107,764-byte download figure includes the earlier 34 MB build. The download directory itself is 2,020,938,849 bytes.
- Minor wording nit, not blocking: the README and manifest describe the tail as starting at "tens of bytes", but the realized minimum is 1 byte.
