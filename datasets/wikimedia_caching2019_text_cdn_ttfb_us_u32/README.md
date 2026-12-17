# Wikimedia Caching Dataset 2019: text-cluster CDN time-to-first-byte (µs, uint32)

Per-request **time to first byte** (Varnish `time_firstbyte`) at one Wikimedia
**text-cluster** (Wikipedia HTML pageview) CDN cache server, from the Wikimedia
Analytics *Caching* dataset released in November 2019. The README calls it "a
restricted public snapshot of the wmf.webrequest table intended for caching
research".

- Source: <https://analytics.wikimedia.org/published/datasets/caching/2019/>
  (`text/cache-t-NN.gz`, 21 files, each exactly 24 consecutive hours)
- Documentation and schema:
  <https://wikitech.wikimedia.org/wiki/Data_Platform/Data_Lake/Traffic/Caching>
- License: CC0-1.0. <https://dumps.wikimedia.org/legal.html>, section
  "Analytics Datasets", says: "All Analytics datasets are available under the Creative
  Commons Zero (CC0) public domain dedication, unless otherwise specified."
  Neither the dataset README nor the wikitech page specifies another license.

## Scope

- Files `cache-t-00.gz` to `cache-t-13.gz`: two consecutive weeks out of the
  21 published days, 1,715,075,532 gzip bytes.
- One sample per day file, every row, in source row order (request time
  order; `relative_unix` starts at `NN * 86400` in file NN).
- Realized output (build of 2026-12-16): 145,278,492 requests, 581,113,968
  bytes of uint32, in 14 samples of 8,652,134 to 13,464,192 values (median
  about 10.36M). 0 rows skipped, 0 timestamp inversions, 0 out-of-day rows.
  Per-day minimum is 124-139 us, maximum 57.9 s to 447.8 s. 544,723 to 674,181
  distinct values per day. 20-29% of values are above 65535.
- Days 14-20 are left out on purpose. All 21 days would come to about 0.87 GB,
  close to the 1 GB cap, and two full weeks already cover the weekly cycle twice.
- The **upload** cluster (`cache-u`, images) is never used. It has a very
  different hit-ratio regime and would mix two materials.

## Columns

The source TSV columns are `relative_unix`, `hashed_host_path_query`,
`response_size` and `time_firstbyte`. Only `time_firstbyte` is emitted.
`hashed_host_path_query` is a salted pseudonymous hash and not a numeric quantity.
`response_size` would be a different quantity and would push the output past
1 GB, so it is left out. `relative_unix` is used only for bookkeeping
(range and inversion counts in `build_stats.json`).

## Conversion

The source prints `time_firstbyte` seconds as Java doubles with microsecond
resolution (`1.83E-4`, `0.214821`). The build computes
`Decimal(token) * 10**6` under a decimal context that traps `Inexact` and
requires the result to be an integer with `0 <= v < 2**32`, then stores it as
little-endian uint32. Any missing token (`''`, `-`, NaN, null, `\N`), any
non-finite or unparseable token, any non-integral value, any negative value,
any overflow or any malformed row makes the build fail. No row is ever skipped
(`skipped_rows = 0` is recorded and verified).

Probe (2026-12-16) on 1,433,848 rows from four files: all values were integral in µs,
the maximum was 58.06 s, 22.6% of values were above 65535, and there were 219,871
distinct values. The distribution is bimodal: cache hits sit around 150-300 µs, and
misses or backend fetches run from about 0.1 s to several seconds.

## Scripts

- `download.sh` fetches the 14 files one at a time. Before each file it checks the
  pinned content-length and etag with a HEAD request. It uses resumable curl
  (`-C -`, retries, stall limits, no `--max-time`) into `.part` files, with
  pauses between files and outer retry loops because the host answers
  HTTP 429 to bursts. `scripts/validate_day.py` checks each file: exact size,
  gzip magic, full decompression with CRC check, exact header, 4 fields per row,
  integer `relative_unix` whose first row falls in the first hour of the day, and
  at least 1M rows. Per-file SHA-256 values go to `download_inventory.jsonl`.
- `build.sh` runs `scripts/build_samples.py`, which writes
  `samples/<id>/time_firstbyte_us_u32/cache-t-NN.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_samples.py`. It first runs a self-test of its
  own converter, which uses exact integer string arithmetic and no `decimal`. It
  then re-derives every sample byte for byte from the gzip files and checks the
  index fields, the stored min/max, non-constancy, use of the upper bytes,
  duplicates, zero skipped rows, and the manifest's sample count and total bytes.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/wikimedia_caching2019_text_cdn_ttfb_us_u32/`.
