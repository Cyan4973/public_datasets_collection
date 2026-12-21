# Hyperliquid perp fills, main venue: per-fill realized PnL (DECIMAL(20,10) unscaled, int64)

Per-fill realized PnL (Hyperliquid `closedPnl`, USDC) of every perpetual-futures
fill on Hyperliquid's own `hyperliquid` venue, for 20 evenly spaced UTC days from
2025-11-18 to 2026-12-14. Each day gives one sample. Values are in file row
order, and both sides of every trade are kept.

**Data credit: [Hydromancer](https://hydromancer.xyz)**, from *Reservoir: Hyperliquid
historical market data* (https://hydromancer.xyz/docs/reservoir), Hugging Face
snapshot [`Hydromancer/hyperliquid-reservoir`](https://huggingface.co/datasets/Hydromancer/hyperliquid-reservoir).
Hydromancer takes the data from Hyperliquid's public chain data.

## License

The dataset card README at the pinned revision `62c3c9408a9bcac3de26227aa2d14018480ea4d8`
has front matter `license: cc-by-4.0`. Its section "Licence and citation" says:
"This data is licensed under CC BY 4.0. You can use, share and build on it,
including for commercial work, as long as you credit Hydromancer and link to
https://hydromancer.xyz." This recipe gives that credit and link above and in
`manifest.toml`. On every run, `download.sh` re-fetches the README at the pinned
revision, checks its SHA-256, and checks that these statements are still present.

## What is collected

| | |
|---|---|
| series | `realized_pnl` (primary, int64 LE, `native_numeric`) |
| source field | `realized_pnl`: Parquet `FIXED_LEN_BYTE_ARRAY(9)`, `DECIMAL(precision 20, scale 10)`, `REQUIRED` |
| value | DECIMAL unscaled integer = USDC x 1e10 (for example `-1076360000` = -0.107636 USDC) |
| natural record | one venue-day file `fills_perp/hyperliquid/fills_perp_hyperliquid_<date>.parquet` |
| days | 20, index `round(k*391/19)` over the 392 daily files: 2025-11-18, 12-09, 12-29, 2026-01-19, 02-08, 03-01, 03-21, 04-11, 05-02, 05-22, 06-12, 07-02, 07-23, 08-13, 09-02, 09-23, 10-13, 11-03, 11-23, 12-14 |
| size | 100,463,328 values, 803,706,624 bytes (2,272,786 values on 2026-03-21 up to 10,676,914 on 2026-09-23) |
| order | file row order, with row groups in file order (the publisher's order) |
| download | about 392 MB of ranges (391,453,333 chunk bytes + 439,057 footer bytes) out of 6.29 GB of source files |

The data is zero-inflated. Opening fills realize nothing and carry exactly 0,
between 47.6% and 52.0% of rows per day across the 20 built days (median about
0.50). The rest are signed and heavy-tailed: gains and losses occur at similar
rates (45.0%-51.2% of nonzeros negative per day). Built per-day extremes range
from -2.58e16 (2026-01-19, about -2.58M USDC) to +8.68e15 (2026-09-23, about
+868k USDC); on 2026-03-21, 55% of nonzeros exceeded 2^31 in magnitude, so the
upper bytes of int64 are used. Nonzero values are almost all multiples of 1e4,
i.e. USDC's 1e-6 granularity: 99.994%-99.9996% per day. The build reports this
share per sample but does not enforce it. The build prints the per-sample zero
share and writes it to `ingest_stats.json`. It warns at a zero share of 0.70 or
more, and flags a single-value fill at 0.80 or more.

### Scope decisions

- **Main venue only.** HIP-3 venue folders (`xyz`, `cash`, `km`, ...) may use
  other collateral tokens and are left out. Every main-venue perp is
  USDC-margined, so mixing coins within a day keeps one unit.
- **Both sides of each trade.** The two rows of a trade hold independent
  account-level PnLs, not mirrored values. Keeping only `crossed = true` rows
  would need a second column, and it would also drop the maker-side
  realizations.
- **One primary series.** The sibling columns (`fee`, `start_position`,
  `price`, `size`) are other quantities with other scales. They are neither
  fetched nor emitted.
- **20 days.** The whole main-venue folder is 130.6 GB, about 5.1M fills per day.
  25 evenly spaced days would come to about 1.03 GB of int64, over the cap, so
  the recipe takes 20 (804 MB).

## Download (`download.sh`)

`resources.tsv`, produced by `scripts/discover.py` on 2026-12-20, pins the
following for each day: path, size, xet hash, LFS SHA-256, footer length, footer
SHA-256, `num_rows`, row-group count, and the byte total of the realized_pnl
chunks. All URLs use the pinned revision.

1. Fetch the README (SHA-256 pinned, license statements checked) and the tree
   listing of `fills_perp/hyperliquid/`. Every pinned size, xet hash and LFS
   SHA-256 must match the listing.
2. For each day, fetch the footer by range GET (last `footer_len + 8` bytes) and
   check it against the pinned SHA-256.
3. `hlpnl.py plan` parses the local footer. It asserts the realized_pnl schema
   (FLBA, length 9, REQUIRED, DECIMAL scale 10, precision 20, in both the
   converted and the logical type), the pinned `num_rows` and row-group count,
   and the pinned chunk byte total. It then prints one byte range per row group.
4. Fetch one range GET per chunk with `curl -L` (HF answers with a 302 to the
   xet CDN). The final 206 response must carry the pinned xet hash as ETag and
   the pinned object size in `Content-Range`, and its length must equal the
   chunk's `total_compressed_size`.
5. `hlpnl.py check-date` decodes the whole day and validates it before writing a
   `.complete` stamp. Re-runs skip completed days and resume partial ones.

Network I/O uses curl only. Python only parses local files.

## Decoding (`scripts/hlpq.py`, pure stdlib)

The Snappy, Thrift-compact and RLE-hybrid code is taken from the accepted
recipe `awsbc_eth_tx_eip1559_fee_bids_wei_i64`. Page decoding is specific to
FLBA DECIMAL:

- Codecs UNCOMPRESSED and SNAPPY.
- DATA_PAGE v1 and DATA_PAGE_V2 (compressed or uncompressed body). A REQUIRED
  column has no levels, so any level bytes or nulls are fatal.
- Encodings PLAIN, and PLAIN_DICTIONARY / RLE_DICTIONARY with a PLAIN FLBA
  dictionary page, including a fallback to PLAIN on dictionary overflow.
- Each 9-byte value is read as a big-endian two's-complement signed integer. A
  value outside int64 raises an error.
- The page walk must consume exactly `total_compressed_size`, and must sum to
  `total_uncompressed_size` and `num_values`.

All 20 built days use PLAIN v1 pages only (4,984 pages), written by parquet-rs 57.0.0; the
other paths are defensive. `scripts/selftest_hlpq.py` exercises all of them on
synthetic data and runs at the start of download, build and verify. It covers
every Snappy tag including overlapping copies, a compressor round trip, the
int64 extremes, int64 overflow, REQUIRED pages carrying levels or nulls, and
corrupt chunks.

## Validation (build and verify)

These conditions are fatal:

- a schema, row-count, row-group or chunk-size pin mismatch
- an undecodable page
- a decoded count that differs from the footer `num_rows`
- a value outside int64
- a sample with fewer than 1,000 values, fewer than 100 distinct nonzero
  values, constant values, or all zeros

Index `min`/`max` are computed from the stored int64 values, and every sample's
SHA-256 is recorded. `verify.sh` re-decodes every day with an independent
conversion (unsigned big-endian, then a two's-complement correction) and
compares bytes. It also checks the index fields, `ingest_stats.json`, the
manifest totals, the 1 GB cap and the acceptance floors.

## Files

- `download.sh`, `build.sh`, `verify.sh`, `manifest.toml`
- `resources.tsv`: pinned files
- `scripts/discover.py`: re-resolves the pins (metadata only, curl)
- `scripts/hlpq.py`, `scripts/hlpnl.py`, `scripts/selftest_hlpq.py`
- outputs:
  - `samples/<id>/realized_pnl/<date>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/ingest_stats.json`
  - logs under `logs/<id>/`
