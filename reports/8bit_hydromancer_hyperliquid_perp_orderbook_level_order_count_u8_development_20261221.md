# Hyperliquid perp order-book level order count uint8 development

## Outcome

Accepted `hydromancer_hyperliquid_perp_orderbook_level_order_count_u8`. It holds the number of resting limit orders at each of the top-20 bid and ask price levels of every main-venue (`dex = 'hyperliquid'`) Hyperliquid perpetual market. The data are 1,440 one-minute L2 snapshots per UTC day, from the Hydromancer Reservoir Hugging Face snapshot.

This family is distinct from both earlier Hyperliquid recipes:
- `hydromancer_hyperliquid_perp_fill_realized_pnl_i64` uses the same archive but a different table (`fills_perp`) and a different quantity (per-fill realized PnL, int64).
- `hyperliquid_btc_l2book_level_size_price_u32` uses a different archive (AWS Public Blockchain Data) and covers BTC only. It emits level resting size and level price, never order counts.

No local or downstream family at any width carries per-level order counts.

## Source and rights

- Source: Hugging Face `Hydromancer/hyperliquid-reservoir`, revision `62c3c9408a9bcac3de26227aa2d14018480ea4d8`, `orderbooks_perps/orderbooks_perps_YYYY-MM-DD.parquet` (365 daily files, 23.1 GB; DuckDB v2.0.0 writer, ZSTD).
- 14 day files pinned in `resources.tsv`: size, xet hash, LFS SHA-256, footer length and SHA-256, num_rows, row groups, chunk byte total. The first file (2025-12-15) is skipped because it starts at 01:04 UTC.
- License: CC BY 4.0. The pinned dataset card (SHA-256 `cc12d8bbfee18f61e7dbb2cf662f1bc3b06b300a8abc859c0e673a98cb517df9`) declares `license: cc-by-4.0`. Its "Licence and citation" section reads: "This data is licensed under CC BY 4.0. You can use, share and build on it, including for commercial work, as long as you credit Hydromancer and link to https://hydromancer.xyz." The card documents `bids`/`asks` as "Top 20 price levels each side. Each level has `px` (price), `sz` (total size) and `n` (number of orders)". The recipe gives the credit and link.
- Access is anonymous HTTPS range GETs. Each final 206 response must carry the pinned xet hash as ETag and the pinned object size. The table holds no personal data, only aggregate book state.

## Shape and conversion

- Only the footer and the `coin`, `dex`, `time`, `bids.list.element.n` and `asks.list.element.n` column chunks are range-fetched: 58,620,788 bytes out of 933.1 MB of source files.
- Decoding uses a pure-stdlib Parquet reader (`scripts/hlobpq.py`): Thrift compact, ZSTD via Python 3.14 `compression.zstd`, RLE-hybrid repetition and definition levels (max rep 1, max def 4), dictionary pages. A synthetic self-test runs first in download, build and verify.
- Natural record: one market's UTC day, stored upstream as one contiguous time-ordered run of 1,440 rows. Reservoir's own layout stores order books per market.
- Per snapshot the sample holds the bid `n` values (source list order, best to deep, up to 20), then the ask `n` values. Snapshots run in time order. Values are written unchanged as uint8.
- Bids and asks stay together in native ladder order, matching the accepted AWS l2Book recipe. Per-snapshot side lengths are kept in the index field `level_layout_rle`.
- Deterministic whole-market-day exclusions, first matching rule wins, every dropped market listed in `ingest_stats.json`:

  | Rule | Market-days dropped |
  |---|---|
  | `snapshot_count != 1440` | 9 |
  | `max_n_gt_255` (BTC 7, ETH 7, TRX 5, ALGO 1, ETC 1; never clipped) | 21 |
  | `single_value_fill` (one value ≥ 80% of the sample) | 563 |
  | `split_run`, `time_order`, `null_slot`, `degenerate` | 0 |

  HIP-3 venues are out of scope and are not counted as drops.

## Accepted output

- Main-venue market-days seen: 2,556; kept: 1,963 (107–160 per day); distinct coins: 192
- Primary samples: 1,963
- Primary values: 112,842,897
- Primary bytes: 112,842,897 (uint8, little-endian)
- Minimum sample: 37,573 values; median: 57,600; maximum: 57,600
- Snapshots: 2,826,720 (2,780,875 at 20/20 levels; 45,845 with a short ladder; no empty side kept)
- Value range 1..250. Shares: 1 = 60.5%, 2 = 23.47%, 3 = 7.24%, 4 = 3.11%, 5 = 1.67%, 6 = 1.06%.
- Per-sample top-value share: 0.057..0.79998, median 0.684
- Strict v2: OK. best_bf 4.894 (`zl.fse`), transformer gap -2.98%. Nearest `tr_ood:cms_LHE_Nuds` at fdist 0.2417 (d_bf 0.209, c_top3 0.211), not a clone. mode_share 0.791.

Caveats: the u8 rule means BTC and ETH appear only on their 7 quieter days each, so the family leans away from the deepest books. The fill rule removes 22% of market-days at exactly the corpus fill-warning threshold, and 455 kept samples sit at a top-value share of 0.75–0.80. Both are documented in the README and manifest.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`, run myself from `/tmp/autocollect/<id>/`: exit 0, `checked=1963`. It confirms every sample byte, every index field, the ingest stats and the manifest totals.
- `build.sh`, `hlob.py` and `hlobpq.py` make no network calls.
- Independent decode:
  - I wrote my own RLE/bit-packing, dictionary and level-to-list decoder (only the Thrift header reader reused).
  - It matched 280/280 kept market-days byte for byte, with 0 mismatches.
  - Row groups covered: 2025-12-16 rg0, 2026-05-05 rg0, 2026-09-21 rg1, 2026-12-14 rg1 and rg2. Market-days I decoded but found missing from the index all belong to dropped markets.
- Byte inspection of 15 samples (spaced picks plus extremes): SHA-256 matches the index; consecutive snapshots repeat 0–0.8% of the time; per-level profiles differ by market; no zeros; no duplicate samples.
- License: read the pinned README locally (SHA-256 matches the pin) and confirmed that the CC BY 4.0 grant covers the dataset including `orderbooks_perps`.
- Novelty:
  - `novelty.py --terms` matched only the two Hyperliquid recipes above, plus registry rows that merely cite one of them.
  - `--type/--instrument/--archive` returned 0/0/0, and `--vocabulary` has no order-count-per-level type.
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus (`ValueError: Invalid IPv6 URL`), so I grepped the authoritative layers (`datasets/`, `attempts/dataset_status.tsv`, `pipeline/candidates.tsv`, `reports/accepted_recipe_audit.tsv`) instead.
- README claims checked against `ingest_stats.json` and the index: per-day table, per-coin `max_n_gt_255` counts, value shares, BTC/ETH kept on 7 days each.
