# Xatu MEV relay builder-bid value uint64 development

## Outcome

Accepted `xatu_mev_relay_builder_bid_value_wei_u64`. Each sample is one Ethereum mainnet beacon slot's MEV-Boost block auction: the `value` (wei the builder offers the proposer) of every distinct relay-received bid for that slot, in relay receipt-time order, as little-endian uint64.

This family differs from the two nearest accepted Ethereum families:
- `xatu_beacon_validator_balances_gwei_u64`: same Xatu archive, but a different table (`canonical_beacon_validators.balance`), quantity and record shape (a whole-registry snapshot in validator-index order).
- `awsbc_eth_tx_eip1559_fee_bids_wei_i64`: per-transaction priority fee per gas from AWS execution-layer tables, in on-chain order.

Here the quantity is the whole-block payment builders bid in a 12 s auction (about 1e15 to 1e17 wei). The values rise within each slot as dozens of builders interleave across 6-9 relays.

Novelty kind: `new_quantity`. The candidate card's `new_modality` claim overstates it, because 64-bit Ethereum wei integers already exist in the corpus.

## Source and rights

- **Source:** ethPandaOps Xatu public parquet exports, `https://data.ethpandaops.io/xatu/mainnet/databases/default/mev_relay_bid_trace/YYYY/M/D.parquet`. The schema page `schema/mev_relay_.md` documents mainnet coverage from 2024-09-13.
- **Pinning:** 52 daily objects in `dates.tsv` (1st and 15th of each month, 2024-10-01..2026-11-15), each pinned by content-length and multipart ETag. Last-Modified is always the day after the date, so none were re-exported. The objects total 97,436,697,246 remote bytes.
- **License:** CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0" and, under License, "Code: MIT / Data: CC BY". It also states "Public parquet files are available to everyone." Attribution is recorded in the manifest.
- **Access:** anonymous HTTPS with Range support, no credentials.

## Shape and conversion

**Download.** The download is footer-driven range projection. Per day it fetches:
- the 8-byte trailer and the footer;
- five column chunks (slot, relay_name, builder_pubkey, timestamp_ms, value) of row group `num_row_groups // 2`.

Every range must return HTTP 206 with the exact length. Every chunk is decoded at download time. Realized transfer: 215,983,284 bytes. The README and manifest say 216,004,309; the 21 kB difference matches the local `plan.tsv` files and does not matter.

**Decoding.**
- The decoder is a pure-stdlib parquet column-chunk reader: Thrift compact, ZSTD via `compression.zstd`, PLAIN dictionary pages, and RLE_DICTIONARY and PLAIN-fallback data pages v1/v2.
- A synthetic ZSTD parquet self-test runs before download, build and verify.
- `value` is UInt256 stored as FLBA(32) little-endian. Every emitted value is below 2^64, so the low 8 bytes are emitted unchanged. Slots holding a larger value would be skipped; there were 0.

**Which slots are emitted.**
- Only interior slots of the chosen row group are kept: strictly inside its slot statistics and outside every other group's range. Every emitted slot is therefore complete.
- Skipped: 45 absent slots, 12 slots with fewer than 100 bids (scraper gaps), and 1 slot containing a `timestamp_ms = 0` row (2025-02-01, slot 10965716).

**Dedup and order.**
- Dedup key: (slot, relay_name, builder_pubkey, timestamp_ms, value). It removes the per-instance copies written by the Xatu relay monitors: 42,211,844 raw rows became 12,392,377 bids.
- The same bid received by two relays stays as two relay records, which matches the table's per-relay semantics.
- Order within a slot: (timestamp_ms, value, relay_name, builder_pubkey).

Only `value` is emitted. The other four columns are used only as keys.

## Accepted output

- Primary samples: 2,669 (one per slot; 20-92 per date across 52 dates)
- Primary values: 12,392,377
- Primary bytes: 99,139,016
- Sample size: min 101, p5 1,480, median 4,272, p99 11,937, max 19,384 values
- Distinct values: 5,058,354
- Most common values:
  - 1e9 wei: 2.78%
  - 1.000001e15 wei: 0.37%
  - 1e8 wei: 0.12%
  - 1 wei: 0.087%
- Zero bids: 1,110
- Bit lengths: 53 bits 21.8%, 54 bits 24.0%, 55 bits 15.0%; tail to 62 bits
- Aggregate SHA-256 over the samples in index order: `04a1c883abd827928ae7f407255c3dc1dd7140b97f63e2b23e5182d90004e5d9`
- Strict v2: OK. Nearest family is `local:cfpb_hmda2023_lar_closing_costs_f64:hmda2023_lender_credits_f64` (fdist 0.289, d_bf 0.33, c_top3 0.35). best_bf 2.61, top op `zl.range_pack`, gap_pct -5.33. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `bash verify.sh` myself (89 s): `verify_summary=ok` with matching bytes, sha256, index fields, manifest totals and skip counts. The independent dedup path is a full sort plus adjacent-duplicate removal.
- **Build has no network access:** build.sh and verify.sh use only local chunks. Grep finds no curl, urllib, socket or http in either script or the Python, and no credentials in any script.
- **Value bytes:** I read all samples with `struct '<Q'`. There are no duplicate sample hashes. One sample (slot 11829885) is a realistic rising bid ladder: 0.00035 → 0.0173 ETH with interleaved builders. The adjacent non-decreasing fraction has median 0.64.
- **Dedup check on raw columns:** I decoded the raw columns for 2026-08-01, 2024-12-15 and 2025-10-01 through the recipe's reader.
  - Full-key multiplicity is dominated by one integer per day: 4x (206,155 of 209,020 keys), 9x (86,446 of 87,215) and 6x (123,087 of 135,601). This is the Xatu instance copying, so the dedup is exact and no instance copies remain.
  - Bids per slot after dedup stay stable across eras even though the raw multiplicity changes from 3x to 9x.
- **Adjacent-equal values:** median 0.108 per sample, max 0.49. They are mostly the same builder's bid recorded by both BloXroute relays in the same millisecond. These are genuine per-relay records, not leftover duplicates.
- **1-gwei bids:** they come from a builder posting 1-gwei bids and reach up to 63% of some 2026-08-01 slots. They are real relay records, and their overall share (2.78%) is far from the fill threshold.
- **Rights:** I opened the xatu-data README (CC BY 4.0 for data) and `schema/mev_relay_.md`. The schema page documents the exact `mev_relay_bid_trace` parquet path and the `value` UInt256 column. It labels `value` "in float64", which is a documentation slip; the bytes are FLBA(32) integers.
- **Novelty:** `novelty.py` URL, term, type/instrument/archive and vocabulary checks found no other MEV, relay-bid or block-auction family, locally or downstream. The only same-archive family is the validator-balance recipe, which uses a different table.
- **Minor, non-blocking nits:**
  - The README's "36-62 interior slots in the probed footers" undercounts the realized 21-94 per date.
  - The quoted transfer of 216,004,309 bytes includes `plan.tsv` files; the range-fetched bytes are 215,983,284.
