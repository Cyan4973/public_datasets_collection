# xatu_libp2p_handle_status_latency_us_u32

Ethereum mainnet consensus-layer P2P telemetry from the ethPandaOps Xatu
`libp2p_handle_status` public parquet exports (CC BY 4.0). Each sample is one
UTC day: the latency of every successful `/eth2/beacon_chain/req/status/1`
RPC exchange between the Xatu cl-mimicry sentries and remote mainnet
consensus peers, in parquet row order, as little-endian `uint32`
microseconds.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/libp2p_.md>
  (section `libp2p_handle_status`: `latency_milliseconds Decimal(10, 3)`,
  "How long it took to handle the status request in milliseconds").
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_handle_status/YYYY/M/D.parquet`
- License: the xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. This is the same bucket and license as the accepted
  `xatu_*` recipes.

## Window

All 349 days from 2024-04-24 to 2025-04-07 are pinned in `dates.tsv` with
content-length, ETag, Last-Modified, footer row count, footer error count and
schema variant. There is no thinning.

- **Start.** 2024-04-24 is the first exported day: the schema page lists
  mainnet from 2024-04-24, and 2024-04-20..23 return 404. It is a partial
  ramp-up day with 1,065 rows, kept as recorded.
- **Empty days.** 2024-04-25 and 2024-06-30 have 0 rows (5,567-byte files).
  They produce no sample and are listed in `ingest_stats.json`.
- **End.** The window stops at the first fleet change. Fleet composition comes
  from the decoded `meta_client_name` chunk of every day (probe 2026-12-16):
  - 2024-04-24 .. 2025-04-07: exactly 4 sentries every day,
    `xatu-cl-mimicry-{sfo3,syd1}-mainnet-{001,002}`. A name prefix
    `ethpandaops/mainnet/` appears part-way through, which is a naming change
    only.
  - 2025-04-08 .. 2025-08-01: 14 sentries (5 ams3 and 5 blr1 added). Daily
    rows rise from 35k to 84k and HEAD size steps from 1.2 to 2.1 MB.
  - 2025-08-02 .. 2025-08-07: 4 sentries (ams3/blr1/sfo3/syd1-001).
  - From 2025-08-08: a different fleet (`xatu-tysm-*`, `mainnet-prysm-geth-tysm-*`)
    with 12-290 MB/day and 3% error rows.

  Following the screening rule "cut at the first step change instead of mixing
  regimes", only the fixed 4-sentry vantage set is kept. Adding Amsterdam and
  Bangalore vantage points changes the peer-distance mix, so the window stops
  there. The card estimated about 460 days and 64 MB; this narrowed window is
  347 samples and 23.2 MB.
- **Schema variants.** Variant A is the 32-column layout. Variant B is a
  35-column layout that adds `direction`, `request_earliest_available_slot` and
  `response_earliest_available_slot`. It is used only on 2024-08-13, which was
  re-exported on 2026-01-28, and its three extra columns are entirely null
  (asserted from the footer null counts). Any other column list is a hard
  error.

## Download (range projection)

`download.sh` never fetches whole files. For each pinned day it does the
following:

1. Checks the HEAD `content-length` and `ETag` against `dates.tsv`, and fails
   if the object changed.
2. Range-GETs the last 8 bytes, then exactly the footer.
3. Runs `scripts/xatu_status.py plan`, which asserts the following and prints
   the byte ranges of three column chunks:
   - one row group, with the row count and error count equal to the pins
   - the column list equal to the pinned variant
   - `latency_milliseconds` is FLBA(5), REQUIRED, converted DECIMAL with scale
     3 and precision 10, logical DECIMAL(3, 10)
   - `error` is an OPTIONAL BYTE_ARRAY
   - ZSTD codec
   - `protocol` footer min = max = `/eth2/beacon_chain/req/status/1/ssz_snappy`
     with 0 nulls
   - the big-endian latency statistics lie in [0, 2^32)
4. Range-GETs those chunks: `latency_milliseconds`, `error`, and
   `meta_client_name`, which is used only for the fleet assertion and never
   emitted. Each response must be HTTP 206 with the exact length;
   `--max-filesize` stops a server that ignores Range. A wrong path returns an
   HTML page with HTTP 200, and this check rejects it.
5. Runs `scripts/xatu_status.py check`, which decodes the three chunks and
   checks:
   - the decoded latency min/max equals the footer statistics
   - the non-null error count equals the pin
   - every sentry name matches the fleet pattern, and the fleet is exactly
     the four sentries

Expected transfer: about 28.6 MB, out of 263,975,028 bytes in the remote
objects.

## Build

- The parquet reader is imported, not copied, from the accepted recipe:
  `datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/xatu_pq.py`
  (Thrift compact, ZSTD via `compression.zstd`, dictionary/RLE pages,
  REQUIRED chunks). Its self-test `selftest_xatu_pq.py` runs before
  download, build and verify.
- `scripts/xatu_status.py` adds `read_optional_chunk` for the nullable
  `error` column. It decodes RLE definition levels (bit width 1) of data page
  v1 (4-byte length prefix) and v2 (uncompressed level section), then
  dictionary or PLAIN values for the present slots.
  `scripts/selftest_status.py` round-trips a synthetic ZSTD chunk that covers
  each of those page shapes, plus FLBA(5) decimals including 0, 2^32-1 and a
  negative value.
- Conversion: `latency_us = int.from_bytes(flba5, "big", signed=True)`. This
  is the DECIMAL(10,3) unscaled integer, i.e. exact microseconds, with no
  rescaling. A value that is negative or >= 2^32 is fatal (none expected:
  the window's max is 57,077,187 µs).
- Filtering: rows whose `error` is non-null are dropped (3,744 of 5,815,987
  rows by footer count). The error messages are "stream reset", "i/o deadline
  exceeded", "EOF" and "session shut down" variants from the mimicry's
  delegate/upstream status path. Filtering uses the error column only, never
  a value threshold. Per-day counts, the error-message histogram, per-sentry
  kept counts and the sub-2 ms fraction are written to
  `filtered/<id>/ingest_stats.json`.
- Order: parquet file order, unchanged. In the probed days (2024-05-15 and
  2025-04-07), `event_date_time` is non-decreasing through the file. The four
  sentries are interleaved, with about 0.7 runs per row, not grouped.
- Output: `samples/<id>/latency_us_u32/<YYYY-MM-DD>.bin`, one file per
  non-empty day, plus `index/<id>/samples.jsonl`. Index `min`/`max` are
  computed from the stored uint32 values.

Only the latency is emitted. Peer IDs, IPs, client names, geo fields, fork
digests and head/finalized slots are never emitted, and apart from the
sentry name used for the fleet check, never fetched.

## Expected output (from the pinned footer counts)

- 347 samples, 5,812,243 values, 23,248,972 bytes
- median of 15,791 values per day (min 1,061 on 2024-04-24, max 36,094)

Probed distribution:

| day | p1 (µs) | p50 (µs) | p90 (µs) | max (µs) | < 2 ms |
|---|---|---|---|---|---|
| 2024-05-15 | 388 | 15,010 | 308,217 | 5,003,037 | 33% |
| 2025-04-07 | 1,240 | 72,515 | 296,097 | 8,691,284 | 19% |

- About 45-51% of values exceed 65535.
- About 0.1% are multiples of 1000, so the values are not ms-quantized.

## Deviation from the screener notes

The screener asked for range-GETs of only the footer, the
`latency_milliseconds` chunk and the `error` chunk. This recipe also fetches
the `meta_client_name` chunk (1.48 MB in total, about 5% of the transfer).
That fetch is the only way to prove that the fleet behind the window is
exactly the four sfo3/syd1 sentries on every day, which is the basis of the
window cut:

- footer min/max statistics would miss a sentry that sorts inside the range
  (e.g. `sfo3-mainnet-003`) or a missing one
- the 2025-04-08 step was diagnosed from this column

Sentry names are matched against a pattern, counted into
`ingest_stats.json`, and never written to samples or the index.

## Caveats (read before judging)

- **Inbound vs outbound.** This era's export has no direction information.
  The `direction` column exists only in the re-exported variant-B day and is
  all null there. The distribution is bimodal: a fast cluster around 0.3-3 ms
  and a wide-area cluster around 150-400 ms. The fast cluster is probably
  status requests handled for inbound peers (local handling) rather than
  outbound round trips. Its share varies from day to day: 1.5-33% below 2 ms
  across the 1st/15th probes. The card's "about 1%" figure came from
  2025-06-01, which is in the excluded 14-sentry era. No documented field
  separates the two, so both are kept as recorded; filtering by value is not
  allowed.
- **Day-to-day mixing.** Daily row counts vary between about 1k and 36k with
  the number of peers the sentries talk to, and the fast/slow mix varies with
  them. The process is the same (same 4 sentries, same table, protocol, unit
  and encoding) but not stationary.
- **Timeout pile-up.** On some days the p90 sits at about 5,000,000-5,400,000 µs,
  which looks like a 5 s timeout plus overhead. Such rows have a null error
  and are kept as recorded.
- **Xatu reuse.** Xatu already supplies five accepted recipes, but all of
  them use chain-state, MEV or EVM-trace tables. This is the first recipe
  from the libp2p network-telemetry tables. The nearest local latency
  families are `huawei_cloud2025_serverless_request_latency_f64` (f64,
  serverless request latency) and `zenodo_starlink_irtt_rtt_i32`
  (single-link 10 ms-cadence probe RTT). No u32 RPC-latency family exists
  locally.
