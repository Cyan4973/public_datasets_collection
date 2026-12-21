# Polymarket BTC 5-minute order-book level sizes (Marketlens, 2026-06-15), float64

Every level update of the Polymarket CLOB order book for all 288 five-minute
"Bitcoin Up or Down" markets of 2026-06-15 UTC. Each value is the absolute
size, in shares and exact to 0.01 share, that a price-change event sets at one
price level of the market's YES-centric book. A size of 0 removes the level.
One sample holds every delta the deposit has for one market, in stored
timestamp order. Values are little-endian float64, the source Parquet DOUBLE
copied bit for bit.

Coverage per market is what the deposit holds. The recipe applies no
filtering:

- The first delta falls between 166.9 s before and 200.2 s after open. The
  median is 36 s before open.
- 58 of the 288 markets have their first delta after open. The smallest
  samples are market 227 (18:55Z, 9,429 values), market 221 (10,060) and
  market 212 (10,330).
- The last delta falls 78.6 to 227.6 s after the scheduled close, and at most
  61.1 s after `resolved_at`.
- These gaps are in the published deposit, which is released whole. Its
  reseed snapshots follow WebSocket reconnections: the card says 1,351 of
  3,889 snapshots carry `is_reseed`. Not every sample is a full
  open-to-resolution lifecycle.

| | |
|---|---|
| Source | Marketlens' own Hugging Face dataset [marketlens/polymarket-btc-5m-l2-depth](https://huggingface.co/datasets/marketlens/polymarket-btc-5m-l2-depth) at revision `e4856cdda097e0897d66f0d383e1940f91309d97`. DataCite records Zenodo DOI [10.5281/zenodo.21933084](https://doi.org/10.5281/zenodo.21933084) (v1.0.0) as `IsIdenticalTo` this repo. |
| License | CC BY 4.0 |
| Download | 291,776,073 bytes (card, `markets.parquet`, `deltas.parquet`) |
| Output | 1 primary series, 288 samples, 41,591,670 values, 332,733,360 bytes |

## Rights chain and attribution

- Marketlens recorded the data live from Polymarket's public CLOB WebSocket
  and Gamma APIs. It publishes the data under CC BY 4.0 on Zenodo (DOI
  10.5281/zenodo.21933084) and in its own Hugging Face repo, which is where
  the recipe downloads from.
- Evidence checked by `download.sh`:
  - The card at the pinned revision (8,878 bytes, pinned SHA-256) has
    `license: cc-by-4.0`, cites the DOI and says "This day is complete".
  - The DataCite record of the DOI lists `rightsIdentifier` `cc-by-4.0`. Only
    that field is checked; the JSON is not hash-pinned. The same record lists
    the Marketlens HF repo as `IsIdenticalTo`.
- The Zenodo API answered 403 (traffic block) from the probing network. Each
  file is pinned by its LFS SHA-256.
- A third-party copy, `Zenodo-ML/Polymarket-Bitcoin-Market-2026-06-15`, was
  the source before repair 1. It is not used now. It re-encodes the same rows
  with parquet-cpp-arrow 26.0.1 in 90 row groups (227,334,369 bytes) and is
  not the depositor's file.
- Polymarket's own terms of service were not reviewed. The license grant comes
  from the depositor.
- Attribution: credit Marketlens and the Zenodo DOI 10.5281/zenodo.21933084.

## Dataset id

The id contains `price` because it comes from the candidate id. Only `size` is
emitted. The mismatch is cosmetic, as in the `nist_ur5` "force" and
`coilstellaration` "curvature" precedents.

## What is collected

- `deltas.parquet` (parquet-cpp-arrow 19.0.1, 291,726,944 bytes) has
  41,591,670 rows in 984 row groups of about 50k rows, one set per market:
  - `market_id`, `snapshot_id`, `side`: dictionary-encoded BYTE_ARRAY
  - `platform_timestamp_ms`, `collected_at_ms`: INT64
  - `price`, `size`: DOUBLE
  - All columns are OPTIONAL, with zero nulls. The file uses ZSTD.
- A delta is an absolute level replacement, not an increment.
- NO-token events are folded into the YES book as `1 - price` with the side
  flipped.
- Emitted: `size` only, series `level_size_shares_f64`.
- Not emitted:
  - `price`: about 99 distinct values on the 0.01 tick in a double, which is
    effectively a 7-bit code, so it would be a width-honesty problem.
  - side, ids and timestamps.
  - `snapshots.parquet`, `trades.parquet`, and the companion World Cup record
    (10.5281/zenodo.21933086), which is a different market regime.
- Sample = one market (natural record: the deposit's delta stream for one
  5-minute market; see the coverage notes above).
  - Rows stay in stored file order. Each market must form exactly one
    contiguous block, even across row-group boundaries.
  - Blocks must appear in `markets.parquet` open-time order.
  - `platform_timestamp_ms` must be non-decreasing inside each market.
  - Any violation is fatal. Nothing is re-sorted or regrouped.
- File name: `<NNN>_<open UTC>_<market_id[:18]>.bin`.

## Homogeneity

- One venue, one contract type and one tick size: all 288 markets have
  `tick_size` 0.01 and last exactly 300 s.
- One day, one collector, one unit (shares, 2 dp).
- Realized output:
  - size = 0 (level removal) is 0.494% of all values. The worst market has
    5.33%, and no value fills more than 5.33% of any sample, far below the
    80% fill limit.
  - Values run from 0 to about 985k shares, all exactly 2 dp.

## Scripts

- `download.sh`:
  - Fetches the three pinned files with curl. `deltas.parquet` uses
    `-C -` resume, retries and a stall bound, with no `--max-time`.
  - Checks size and SHA-256.
  - Checks the DataCite `rightsList` of the DOI for `cc-by-4.0`.
  - Runs `scripts/polymarket_size.py preflight`: PAR1 magic, writer, exact
    schema, row and row-group counts, footer null counts, the 288-market
    spine, and a size decode check on the first and last row groups.
- `build.sh`: decodes the `market_id`, `platform_timestamp_ms` and `size`
  columns, segments the rows, checks the values and writes the samples and
  `index/<id>/samples.jsonl`.
- `verify.sh`:
  - Re-checks the hashes.
  - Re-segments independently with `itertools.groupby` and checks 2 dp
    exactness via the shortest repr string.
  - Byte-compares every re-derived block with the sample files.
  - Recomputes every index field from the stored float64, including min/max.
  - Rejects degenerate, duplicate and stray samples, and checks the manifest
    counts.
- `scripts/olmopq.py` and `scripts/selftest_olmopq.py` are verbatim copies of
  the pure-stdlib Parquet reader from the accepted
  `hf_olmo_power_telemetry_nvml_gpu_power_mw_u32` recipe, plus its synthetic
  round-trip self-test.

## Novelty and risks

- `novelty.py --terms polymarket marketlens "prediction market"` finds no
  recipe, registry or downstream match.
- The nearest families are the crypto order books:
  - `binance_usdm_futures_bookdepth_btc_eth_2024_w01`
  - `binance_usdm_futures_bookticker_2024_w01`
  - `hyperliquid_btc_l2book_level_size_price_u32`
  - Those are exchange spot or perp books on price-scale lattices, and mostly
    snapshots rather than per-event absolute level replacements on a bounded
    [0,1] probability book.
- Size is a 2-decimal quantity, so the cent-lattice money families are also
  Strict v2 neighbours to watch.
- Strict v2 gate result (repair-1 build, 2026-12-20): verdict OK, no clone.
  - Nearest family: `cfpb_hmda2023_lar_closing_costs_f64` / `hmda2023_lender_credits_f64`
    (a cent-lattice money column) at fdist 0.2896. The clone threshold is 0.15.
  - The compression metrics are close to that neighbour: d_bf 0.024 and c_top3 0.030.
    Only fdist keeps the pair apart.
  - Next nearest: GTDB archaea branch lengths (fdist 0.295) and HMDA discount points (0.309).
  - Candidate best_bf 3.72, gap +0.69%, mode share 1.24%.
- Scope is one day, which is the complete scope of the deposit.

## Repair 1: switch to the depositor's file

- Until repair 1, `deltas.parquet` came from the Zenodo-ML re-encode (90 row
  groups, writer 26.0.1). It now comes from the Marketlens original (984 row
  groups, writer 19.0.1, SHA-256 `5796c8ce…`).
- Before the rebuild, the 288 index lines `sample_path sha256` were saved in
  index order. Their newline-joined list hashes to SHA-256
  `fa5006c2251c22b692d77c8e4dfcf4beec6b414f5a099d41fa06f000959272a4`.
- Rebuild comparison: done in the repair-1 build phase. Rebuilding from the depositor's
  deltas.parquet gives the same 288 sample files byte for byte: the `sample_path sha256` list
  matches line for line and still hashes to `fa5006c2…272a4`. `samples.jsonl` is also
  identical, field for field, to the pre-repair index. The two Parquet encodings therefore
  carry the same rows in the same stored order.
