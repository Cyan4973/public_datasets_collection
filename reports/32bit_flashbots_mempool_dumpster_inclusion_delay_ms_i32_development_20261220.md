# Flashbots Mempool Dumpster inclusion-delay int32 development

## Outcome

Accepted `flashbots_mempool_dumpster_inclusion_delay_ms_i32`. One sample is one published UTC day of the Flashbots Mempool Dumpster for Ethereum mainnet. It contains the per-transaction mempool-to-inclusion delay in integer milliseconds (`inclusionDelayMs = includedBlockTimestamp − timestamp`) for every included transaction, in published receive-time order.

No other family in the corpus holds this quantity. The local Ethereum families (`xatu_*`, `awsbc_eth_tx_eip1559_fee_bids_wei_i64`) hold balances, fees, gas, bids, program counters and libp2p RPC latency. The local latency families (`xatu_libp2p_handle_status_latency_us_u32`, `zenodo_starlink_irtt_rtt_i32`, `wikimedia_caching2019_text_cdn_ttfb_us_u32`) hold network round-trips. This series is a queue waiting time quantized to the 12 s slot. Inside each block it falls in a sawtooth, on top of a heavy multi-slot tail and a small negative band; the negative band exists because block timestamps are slot starts.

## Source and rights

- Source: `https://mempool-dumpster.flashbots.net/ethereum/mainnet/{YYYY-MM}/{YYYY-MM-DD}.parquet` (parquet-go writer), plus `{YYYY-MM-DD}_summary.txt`.
- Pins: 98 days in `days.tsv`, each with parquet size, footer length, footer SHA-256 (which pins every chunk offset and length), row count and row-group count.
- Bytes fetched: 520,949,216 projected column-chunk bytes (four INT64 columns: `timestamp`, `includedAtBlockHeight`, `includedBlockTimestamp`, `inclusionDelayMs`). The full parquet objects total about 82 GB and are never fetched.
- License: CC0-1.0. The landing page states "The data is dedicated to the public domain under the CC-0 license". The GitHub README separates `Code: MIT` from `Data: CC-0 public domain`. `download.sh` re-checks the landing-page statement.
- Safety: hashes, addresses, calldata and raw transactions are never downloaded, and only the delay is emitted.

## Shape and conversion

- Window: every UTC day from 2023-09-25 to 2023-12-31. Earlier files were backfilled in one pass with a single cutoff of 2023-09-24 17:56 UTC; their delays run to about 47 days, some beyond int32, so they form a different censoring regime and are excluded. From 2023-09-25 on, inclusion is resolved to about D+1 04:00 UTC. Both scripts enforce that every included block timestamp falls before D+1 06:00 UTC.
- Decode: a pure-stdlib thrift-compact footer parser plans the byte ranges. Each page is a GZIP DATA_PAGE with PLAIN encoding, no dictionary and no definition levels, decoded as little-endian int64. Any other layout is rejected.
- Filter: rows are kept when `includedAtBlockHeight != 0`. The filter is not `delay != 0`, so the 3,663 genuine 0 ms values stay. Not-included rows (delay 0, block timestamp 0) are excluded, never emitted.
- Narrowing: INT64 is narrowed to `<i` unchanged. A value outside int32 is fatal, and none occur (`dropped_out_of_int32 = 0`).
- Order: published row order, which is receive-time order, with zero inversions over 116,099,300 rows. Nothing is sorted.

## Accepted output

- Days (samples): 98
- Parquet rows decoded: 116,099,300
- Primary values (included transactions): 92,156,939
- Primary bytes: 368,627,756
- Smallest sample: 797,528 values
- Median sample: 939,484 values
- Largest sample: 1,141,492 values
- Value range: −11,982 to 100,678,451 ms
- Negative values: 1,801,543 (1.3–2.6 % per day)
- Values beyond 16 bits: 2.0–5.5 % per day
- Summary cross-check (Unique / Included / Not included): delta 0/0/0 on all 98 days
- Cutoff margin before D+1 06:00 UTC: 6,937–14,281 s
- Aggregate SHA-256: `333c1875e66a84b65beb22011e7a3a7ce287b4744051383875cda631a5c286a8`
- Strict v2: STRONG. The nearest family is `ga_ausaem20_tempest_em_hprg_windows_f32` at fdist 0.663, with best_bf 3.41 (`zl.delta_int`) and gap_pct −7.8 %. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I re-ran it; exit 0. On all 98 days it confirmed the arithmetic identity, the zero policy for not-included rows, the regime bound, the summary match and byte equality.
- Independent decode: a small parser of my own decoded row group 0 of the raw chunks for 2023-09-25, 2023-11-15 and 2023-12-31.
  - Every included block timestamp is ≡ 11,000 mod 12,000 ms, i.e. on the post-Merge slot starts counted from genesis 1606824023.
  - Receive timestamps start at 00:00 UTC on day D, with 0 inversions.
  - `delay == bt − ts` holds on every included row.
  - Block heights run 18.21 M–18.91 M, consistent with mainnet in late 2023.
- Regime boundary: the stale local 2023-09-23 chunks have a maximum included block timestamp of 2023-09-24T17:56:47Z, with delays up to 39.7 h. For 2023-09-25 the maximum is 2023-09-26T03:56:59Z. This confirms the reason for excluding the earlier days.
- Distributions: profiled all 98 samples with `array`/`struct`. Per-day medians are 6.49–6.99 s. The sawtooth shows as about 92 % negative adjacent differences. All 98 sample SHA-256 values are distinct and no value dominates.
- Rights: I fetched the landing page and the README myself; both state CC-0 for the data. The recipe contains no credentials.
- Novelty:
  - Term search and breadth-key search: no match outside this candidate apart from an unrelated relay-bid family.
  - `novelty.py --url` crashed on an unrelated malformed URL in another recipe, so I grepped the layers for the host directly and found only this candidate.
- Caveats, all disclosed in the README:
  - The collector set changes slightly: Infura is present in September but absent by 2023-12-31. Each collector sees about 95 % of included transactions, so first-seen times are essentially unchanged.
  - Column chunks have no published checksum. Integrity rests on the pinned footer SHA-256, the gzip CRCs, the exact chunk lengths, the summary match and the delay identity.
  - `.data/downloads/` also holds 25 stale August–September day folders from earlier phases. The build does not read them.
