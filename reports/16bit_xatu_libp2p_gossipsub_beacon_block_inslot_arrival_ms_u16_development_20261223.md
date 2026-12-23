# Xatu libp2p gossipsub beacon-block in-slot arrival delay uint16 development

## Outcome

Accepted `xatu_libp2p_gossipsub_beacon_block_inslot_arrival_ms_u16`. Each sample is one UTC day of Ethereum mainnet consensus-layer gossip telemetry. It holds the delay in milliseconds between a slot's wall-clock start and the moment each of the four ethPandaOps Xatu cl-mimicry sentries (2x sfo3, 2x syd1) received that slot's beacon block on the libp2p gossipsub `beacon_block` topic.

This family is distinct from the accepted `xatu_libp2p_handle_status_latency_us_u32`. That recipe uses a different table (`libp2p_handle_status`) and a different quantity: request/response Status RPC round-trip in µs at 32 bits. This recipe measures broadcast block arrival after the slot deadline in ms at 16 bits. No local or downstream family measures block propagation delay at any width.

## Source and rights

- Source: ethPandaOps Xatu public parquet exports, `https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_gossipsub_beacon_block/YYYY/M/D.parquet`. Each object is one daily partition on `slot_start_date_time`, written by parquet-cpp with ZSTD in a single row group.
- Pins: 347 days (2024-04-26 .. 2025-04-07) in `dates.tsv`, each with content-length, ETag, Last-Modified and footer row count.
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0", its License section says "Code: MIT / Data: CC BY", and it states "Public parquet files are available to everyone." `schema/libp2p_.md` documents the exact table and columns. This is the same bucket and license as the 9 accepted `xatu_*` recipes.
- Safety: only delays are emitted. `meta_client_name` (ethPandaOps' own sentry names) is used only to assert the fleet. Peer IDs, IPs and geo fields are never fetched.

## Shape and conversion

- **Download.** `download.sh` checks each day's size and ETag. It then range-GETs the footer and four column chunks: `propagation_slot_start_diff`, `slot`, `wallclock_slot` and `meta_client_name`. That is 82,943,996 bytes transferred, out of 481,574,233 remote bytes.
- **Decoding and checks.** The shared pure-stdlib `xatu_pq.py` reader decodes the chunks, imported from the accepted MEV recipe. Every footer is checked for the 37-column schema, the row count, UINT_32 typing and the day's slot range. Every row must come from the four pinned sentries, and slots must be non-decreasing.
- **Selection.** Rows with `slot == wallclock_slot` are kept: the block was received during its own slot. The dropped rows are 2,989,496 past-slot rows and 313 pre-slot rows (wrapped UInt32), 23.5% of all rows. On the days I checked, 97-99.5% of past-slot rows re-deliver a (slot, sentry) pair already received in-slot, 11 to more than 300 slots later, with diffs of 12,000 ms or more. The filter keeps first-delivery propagation.
- **Conversion.** The native UInt32 value is written unchanged as little-endian uint16, in parquet row order. Any in-slot value outside [0, 12000) is fatal, and none occurred. Index min/max are computed from the stored uint16 values.
- **Window end.** The window stops before the fleet grew from 4 to 14 sentries on 2025-04-08. 2024-06-30 has 0 rows and gives no sample.

## Accepted output

- Pinned days: 347; non-empty: 346
- Primary samples: 346 (one per UTC day)
- Primary values: 9,736,765
- Primary bytes: 19,473,530
- Sample size: min 1,898 values (2024-06-29, upstream outage), median 28,530, max 28,740
- Values: 0 .. 11,991 ms, 9,731 distinct, p1/p50/p99 = 722 / 1,891 / 3,792 ms, 99.99% above 255
- Source rows: 12,726,574. Kept rows per sentry: 2.43-2.44M each.
- Kept rows per slot: 2,394,982 slots with 4, 35,436 with 3, 16,643 with 2, 17,101 with 1, and 20 slots with 5-8. The 62 repeated slot/sentry rows carry distinct values, consistent with competing blocks.
- Aggregate decoded SHA-256 (sample bytes concatenated in date order): `f73b36e23555d4b3894b4cd9f6aa45f34aa44b41a0a4d53993f2659112c5df6a`
- Strict v2: OK. The nearest family is `r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16` (fdist 0.1825, d_bf 0.058, c_top3 0.062, not a clone). best_bf 1.50 with zl.delta_int; gap_pct -0.47.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it passed. It re-derives all 346 samples byte-for-byte through an independent path and compares index fields, sha256, ingest stats and manifest totals.
- **Bytes.** I decoded 11 samples with `struct`. The values are integer ms with plausible propagation quantiles, the largest single-value share is 0.0053, and zlib gives 1.22-1.26x.
- **Per-sentry decode.** I re-decoded 2025-01-02, 2024-10-16 and 2024-06-25 by sentry. sfo3 and syd1 have different medians, and one sentry can show narrow spikes on a 500 ms lattice: instrument behaviour, recorded as is. Within-slot sentry order is arbitrary upstream order, not a fixed-stride interleave.
- **Dropped rows.** On 2024-06-21, 2024-10-15 and 2024-04-26 I confirmed that past-slot rows are late re-deliveries of pairs already seen in-slot, with all diffs of 12,000 ms or more. The selection is semantic, not a value cut that hides material.
- **Rights.** I read the xatu-data README license statements and the raw `schema/libp2p_.md` section for this table. No credentials appear in any script, and build.sh uses only local files.
- **Novelty.** `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` found no block-propagation family. `--url` crashes on a malformed recipe URL inside the tool, so I grepped manifests, the registry and the ledger instead.
- **Cosmetic notes, no action needed.**
  - The builder summary says 10 accepted xatu recipes; there are 9, and the README correctly says 9.
  - The download log total is 2,776 bytes (347 x 8) below the manifest's expected-transfer figure, a counting difference only.
