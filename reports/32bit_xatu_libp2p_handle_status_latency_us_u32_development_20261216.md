# Xatu libp2p_handle_status Status-RPC latency uint32 development

## Outcome

Accepted `xatu_libp2p_handle_status_latency_us_u32`, built from the ethPandaOps Xatu public parquet exports of the Ethereum mainnet consensus-layer P2P table `libp2p_handle_status`.

This is the first recipe from the Xatu libp2p network-telemetry tables. The five accepted `xatu_*` recipes all come from chain-state, MEV or EVM-trace tables: `canonical_beacon_validators`, `canonical_execution_block`, `canonical_execution_transaction`, `canonical_execution_transaction_structlog` and `mev_relay_bid_trace`. The emitted quantity is the latency of each `/eth2/beacon_chain/req/status/1` exchange between a Xatu cl-mimicry sentry and a remote mainnet consensus peer.

Network latency already exists in the corpus at 32 bits (`zenodo_starlink_irtt_rtt_i32`, a single-link probe RTT) and as f64 serverless request latency. The novelty is therefore new content in a known modality. The bytes are distinct, though: Strict v2 measured OK, and the nearest family, `sec_midas_stock_day_cancel_messages_u32`, sits at fdist 0.298.

## Source and rights

- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_handle_status/YYYY/M/D.parquet`. These were written by parquet-cpp 1.5.1 with ZSTD and one row group per day.
- Schema: `schema/libp2p_.md` of github.com/ethpandaops/xatu-data. It defines `latency_milliseconds Decimal(10, 3)` as "How long it took to handle the status request in milliseconds", with mainnet available from 2024-04-24.
- Pinning: 349 days, each pinned in `dates.tsv` by content-length, single-part-MD5 ETag, Last-Modified, footer row count, footer error count and schema variant.
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0" and, in its License section, "Code: MIT / Data: CC BY". Its dataset table marks Consensus Layer P2P as available as Public Parquet Files and adds "Public parquet files are available to everyone."

## Shape and conversion

- **Natural record.** Each natural record is one UTC-day parquet partition. A sample is the latency of every row in that day's single row group, in parquet file order (non-decreasing event time, with the four sentries interleaved).
- **Range projection.** `download.sh` never fetches whole files. It range-GETs the trailer, the footer and three column chunks: `latency_milliseconds`, `error` and `meta_client_name`. The `meta_client_name` chunk is used only to assert the fleet and is never emitted. The transfer was 28,580,810 bytes, against 263,975,028 bytes of remote objects.
- **Conversion.** The 5-byte big-endian two's-complement FLBA is the DECIMAL(10,3) unscaled integer, which is exact microseconds. It is written unchanged as little-endian uint32, with no rescaling or rounding.
- **Footer checks.** Each footer must have FLBA(5) with scale 3 and precision 10, the ZSTD codec, protocol min = max = status v1, and latency statistics inside [0, 2^32). Any drift is fatal.
- **Filtering.** Rows with a non-null `error` are dropped: 3,744 of 5,815,987 rows, equal to the footer null counts pinned per day. No value-based filtering is applied.
- **Window.** It runs from the first export, 2024-04-24, through 2025-04-07, the last day of the fixed four-sentry fleet: `xatu-cl-mimicry-{sfo3,syd1}-mainnet-{001,002}`, asserted per day. On 2025-04-08 ten ams3/blr1 sentries join, and from 2025-08-08 a different fleet takes over. Both are excluded so the family stays one fixed vantage set.
- **Empty days.** 2024-04-25 and 2024-06-30 have 0 rows and produce no sample.
- **Shared reader.** The parquet reader is imported in place from `datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/xatu_pq.py`. A new OPTIONAL-column decoder for `error` is self-tested on synthetic ZSTD pages on every run.

## Accepted output

- Pinned days: 349 (contiguous 2024-04-24 .. 2025-04-07); empty days: 2
- Primary samples: 347
- Primary values: 5,812,243
- Primary bytes: 23,248,972
- Smallest sample: 1,061 values (2024-04-24, the partial first day)
- Median sample: 15,791 values
- Largest sample: 36,094 values
- Distinct values overall: 860,285
- Share of values above 65535: 60.9%
- Realized quantiles: p1 454 µs, p10 1,812, p50 153,801, p90 591,342, p99 5,404,335, max 57,077,187
- Kept rows by sentry: sfo3-001 1,552,386; sfo3-002 1,480,396; syd1-001 1,399,321; syd1-002 1,380,140
- Sub-2 ms share: 13.1% overall, and 0.8%-41.4% per day. The manifest/README phrase "about 1.5-33%" understates this range.
- Aggregate SHA-256 of the samples concatenated in index order: `92e133c4fd38dfb06402e24e31e8bb1e8b17c5d43acd09ccfa41f7a52b8bcfbd`

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it passed. It re-derives every sample through a separate `>q` path and compares bytes, index fields, ingest stats and manifest totals. It also runs the degeneracy checks: top value under 50%, distinct values at least 20% per sample, at least 100k distinct overall, and at least 10% of values above u16. Both self-tests passed. `build.sh` uses only local files.
- **Bytes.** I unpacked 9 samples spread over the window with `struct`. The values are plausible µs latencies: a fast cluster at about 0.3-3 ms, a WAN cluster at about 150-400 ms, and a pile-up near the 5 s timeout. About 0.1% of values are multiples of 1000, the top value occurs at most 24 times per sample, and the third byte is in heavy use, so the u32 width is honest.
- **Independent decode.** My own minimal Thrift-compact plus `compression.zstd` decoder read the latency dictionary page for 2024-05-15, 2024-08-13 (variant B) and 2025-04-07. Each emitted sample's value set is a subset of that dictionary, and the dictionary values missing from the sample are no more than the dropped error rows (2/2, 19/21, 5/5).
- **License.** I read the xatu-data README License section and dataset table, and the `schema/libp2p_.md` path template, directly.
- **Novelty.** `novelty.py --terms` and the breadth-key queries found no prior use of this table. `--url` crashed on an unrelated malformed URL in some other recipe (a tooling issue), so I grepped all `datasets/` manifests and scripts by hand for the `data.ethpandaops.io` table paths. Only the five non-libp2p tables appear. `transformer/source_data` has no Xatu or libp2p material.
- **Strict v2 (driver).** OK, best_bf 1.685 with top op `zl.range_pack`, gap 0.0%, mode share 0.28%, and no redundant, sibling, fill or interleave flags.
- **Homogeneity.** One table, protocol, schema, unit and fleet, all asserted per day. The bimodal fast/WAN mix is a property of the single documented quantity, and no direction field exists in this era to separate the two modes, so keeping both as recorded is correct.
