# Hyperliquid perp order books, main venue: resting-order count per price level (uint8)

The number of resting limit orders (`n`) at each of the top-20 bid and ask price
levels of every perpetual-futures market on Hyperliquid's own `hyperliquid`
venue. The data are one-minute L2 book snapshots, 1,440 per UTC day, for 14
evenly spaced days from 2025-12-16 to 2026-12-14. One market-day gives one
sample. Each sample holds every snapshot in time order, and each snapshot is its
bid levels followed by its ask levels, in source list order.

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
revision and checks its SHA-256, which is the same pin as the accepted
`hydromancer_hyperliquid_perp_fill_realized_pnl_i64`. It also checks that the
license statements and the orderbook column documentation are still present.

## What is collected

| | |
|---|---|
| series | `level_order_count` (primary, uint8, `native_numeric`) |
| source field | `bids.list.element.n`, `asks.list.element.n`: Parquet INT32, converted type UINT_32, inside `OPTIONAL LIST<STRUCT<px, sz, n>>` (max repetition level 1, max definition level 4) |
| value | number of orders resting at that price level (the Hyperliquid `l2Book` `n`) |
| natural record | one market (`dex = 'hyperliquid'`, `coin`) over one UTC day: 1,440 one-minute snapshots, stored as one contiguous time-ordered run of rows in the day file |
| layout | per snapshot `[bid n x up to 20]` then `[ask n x up to 20]`, so about 57,600 values per sample |
| days | 2025-12-16, 2026-01-13, 02-10, 03-10, 04-07, 05-05, 06-02, 06-29, 07-27, 08-24, 09-21, 10-19, 11-16, 12-14 |
| size | 1,963 samples, 112,842,897 values = 112,842,897 bytes (uint8) |
| download | 58.6 MB of byte ranges (5 of 13 column chunks per row group, plus footers) out of 933 MB of source files |

Per-snapshot level counts are mostly 20/20. A few snapshots have 17-19 levels on
a side, and a very few have an empty side (0 levels, Parquet definition level 1).
Each index row records them in `level_layout_rle` as `[bid_levels, ask_levels,
run]` triples, so the bid/ask boundary of every snapshot can be recovered.

Value distribution over all 1,963 kept market-days: 1 is 60.5% of values, 2 is
23.5%, 3 is 7.2%, 4 is 3.1%, 5 is 1.7%, 6 is 1.1%, with a long tail up to 255
near the touch of liquid markets.

Realized scope per day (main-venue markets / kept / dropped by reason):

| date | main markets | kept | snapshot_count | max_n_gt_255 | single_value_fill |
|---|---|---|---|---|---|
| 2025-12-16 | 186 | 154 | 0 | 2 | 30 |
| 2026-01-13 | 186 | 150 | 0 | 1 | 35 |
| 2026-02-10 | 190 | 156 | 0 | 3 | 31 |
| 2026-03-10 | 190 | 155 | 0 | 3 | 32 |
| 2026-04-07 | 190 | 160 | 0 | 3 | 27 |
| 2026-05-05 | 191 | 154 | 8 | 2 | 27 |
| 2026-06-02 | 179 | 132 | 0 | 3 | 44 |
| 2026-06-29 | 176 | 140 | 1 | 2 | 33 |
| 2026-07-27 | 177 | 157 | 0 | 1 | 19 |
| 2026-08-24 | 177 | 111 | 0 | 0 | 66 |
| 2026-09-21 | 178 | 107 | 0 | 0 | 71 |
| 2026-10-19 | 178 | 133 | 0 | 1 | 44 |
| 2026-11-16 | 179 | 125 | 0 | 0 | 54 |
| 2026-12-14 | 179 | 129 | 0 | 0 | 50 |
| **total** | 2,556 | 1,963 | 9 | 21 | 563 |

No market-day was dropped for `split_run`, `time_order`, `null_slot` or
`degenerate`.

### Scope decisions

- **Main venue perps only.** The table also holds the HIP-3 venues (`xyz`,
  `cash`, `km`, `flx`, `vntl`, `hyna`, `para`, ...). These are separate
  books with separate participants, so they are left out (counted per day as
  `other_dex_markets` in `ingest_stats.json`). Spot and HIP-4 outcome books are
  in other tables and are not used.
- **Skipped first file.** The archive's first file (2025-12-15) starts at
  01:04 UTC, so every market there has 1,376 snapshots. The days are spaced over
  the other 364 files instead.
- **Whole market-days are excluded, never clipped**, by these rules. The first
  matching reason wins, and `ingest_stats.json` lists every dropped market with
  its reason:
  1. `split_run`: the market's rows are not one contiguous run in the file.
  2. `snapshot_count`: the market does not have exactly 1,440 snapshots, e.g. a
     market listed or delisted during the day (TON had 563 on 2026-06-15).
  3. `time_order`: snapshot times are not strictly increasing, or fall outside
     the file's UTC day.
  4. `null_slot`: the day has a null bids/asks list, a null level element or a
     null `n`. None was seen in the probes. Empty lists are kept.
  5. `max_n_gt_255`: any level holds more than 255 orders. The u8 width is honest
     only on the rest. 21 market-days in total, 0-3 per day: BTC 7, ETH 7, TRX 5,
     ALGO 1, ETC 1 of the 14 days (BTC and ETH are kept on the other 7 days).
     Probe examples (2025-12-16: BTC max
     256, ETH max 264; 2026-06-15: BTC 360, ETH 305), and TRX on the skipped 2025-12-15 file
     (490). Next-highest market maxima on 2026-06-15 were about 125 (CC, KAS).
     **The collected family is therefore biased away from the deepest books:
     BTC and ETH appear only on their quieter days.**
  6. `single_value_fill`: one value is 80% or more of the sample. These are very
     thin markets where almost every level is a single order. 19 to 71 per
     day, 563 of 2,556 main-venue market-days in total (more in the quieter
     second half of 2026). They would trip the corpus single-value fill
     warning and are weak material.
  7. `degenerate`: fewer than 1,000 values or fewer than 2 distinct values.
- **One primary series.** Bids and asks are one quantity, orders per level,
  under the same generation process. They are kept together in their natural
  per-snapshot ladder layout rather than split into two sibling series with the
  same statistics. Prices and sizes (`px`, `sz`, stored as text) are other
  quantities and are not fetched.
- **14 days.** 107-160 market-days survive per day, at about 57,500 values
  each (6.2-9.2 MB per day), 112.8 MB in total. The whole table is 365 days
  and 23.1 GB of source.

## Download (`download.sh`)

`resources.tsv`, produced by `scripts/discover.py` on 2026-12-21, pins the
following for each day: path, size, xet hash, LFS SHA-256, footer length, footer
SHA-256, `num_rows`, row-group count, and the byte total of the five fetched
column chunks. All URLs use the pinned revision.

1. Fetch the README (SHA-256 pinned, statements checked) and the tree listing of
   `orderbooks_perps/`. It must hold 365 files, and every pinned size, xet hash
   and LFS SHA-256 must match.
2. For each day, fetch the footer by range GET (last `footer_len + 8` bytes) and
   check it against the pinned SHA-256 and the trailing `PAR1`.
3. `hlob.py plan` parses the local footer. It asserts the schema (types,
   converted types, repetition path, max levels), the ZSTD codec, the pinned
   `num_rows` and row-group count, and the chunk byte total. It then prints one
   byte range per column chunk.
4. Fetch one range GET per chunk with `curl -L` (HF answers with a 302 to the
   xet CDN). The final 206 response must carry the pinned xet hash as ETag and
   the pinned object size in `Content-Range`, and its length must equal the
   chunk's `total_compressed_size`.
5. `hlob.py check-date` decodes the whole day and applies the market-day rules
   (at least one market-day must survive) before it writes a `.complete` stamp.
   Re-runs skip completed days and re-fetch only missing chunks.

Network I/O uses curl only. Python only parses local files.

## Decoding (`scripts/hlobpq.py`, pure stdlib)

The Thrift-compact and RLE-hybrid code comes from the accepted
`hydromancer_hyperliquid_perp_fill_realized_pnl_i64` (`scripts/hlpq.py`). This
reader adds:

- the ZSTD codec, through Python 3.14 `compression.zstd`, or else the `zstd` CLI
- repetition and definition levels: in DATA_PAGE v1 they sit inside the
  compressed body with 4-byte length prefixes; in DATA_PAGE_V2 they are
  uncompressed, with their lengths in the header
- a schema walk that derives each leaf's max levels
- dictionary and PLAIN values for INT32, INT64 and BYTE_ARRAY
- list assembly from levels. `rep == 0` starts a row. Definition levels mean:
  0 null list, 1 empty list, 2 null element, 3 null `n`, 4 value.

The probed files use dictionary pages plus RLE_DICTIONARY v1 data pages only.
The other paths are defensive. `scripts/selftest_hlobpq.py` builds synthetic
chunks with an independent Thrift writer, RLE encoder and ZSTD compressor. It
covers every definition level 0-4, including null lists, empty lists, null
elements and null leaves mixed in pages; v1 and v2 pages (compressed and
uncompressed); dictionary, PLAIN and dictionary-overflow chunks; flat
BYTE_ARRAY/INT64 columns; the footer and schema walk; and error paths (levels
above max, continuation of an empty or null list, size, count and trailing-byte
mismatches, unsupported codec). It runs at the start of download, build and
verify.

## Validation (build and verify)

These conditions are fatal:

- a schema, codec, row-count, row-group or chunk-size pin mismatch
- an undecodable page
- an assembled row count that differs from the row-group rows
- a day with no surviving market-day

`verify.sh` re-decodes every day and rebuilds the level lists with an
independent assembler (it splits at `rep == 0`). It regroups markets with a
dictionary rather than the build's run walk, and re-applies the same rules and
missing-value policy. It then re-serializes with `struct` and compares every
sample byte and every index field: min/max from the stored uint8, SHA-256,
layout, top-value share, and first/last time. It also checks the per-day
kept/dropped counts in `ingest_stats.json`, that there are no stray sample
files, the manifest totals, the 1 GB cap and the acceptance floors.

## Files

- `download.sh`, `build.sh`, `verify.sh`, `manifest.toml`
- `resources.tsv`: pinned files
- `scripts/discover.py`: re-resolves the pins (metadata only, curl)
- `scripts/hlobpq.py`, `scripts/hlob.py`, `scripts/selftest_hlobpq.py`
- outputs:
  - `samples/<id>/level_order_count/<date>/<coin>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/ingest_stats.json`
  - logs under `logs/<id>/`
