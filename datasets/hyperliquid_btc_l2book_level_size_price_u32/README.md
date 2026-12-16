# hyperliquid_btc_l2book_level_size_price_u32

Hyperliquid BTC perpetual on-chain order book: L2 depth snapshots (20 bid + 20 ask levels,
~0.55 s cadence) from the Hyperliquid folder of the AWS Public Blockchain Data bucket. The
recipe emits the **resting size of each level in exact 1e-5 BTC lots** and the **price of each
level in whole USD**, both as little-endian `uint32`.

## Source

- Registry: <https://registry.opendata.aws/aws-public-blockchain/>
  (`s3://aws-public-blockchain`, us-east-2, anonymous, not requester-pays).
- Objects: `v1.1/hyperliquid/mainnet/market_data/YYYYMMDD/H/l2Book/BTC.lz4`, one per UTC
  hour, re-uploaded 2026-11-03. Each is an LZ4 frame (lz4 1.9 CLI: independent 4 MiB blocks,
  content checksum) holding JSON Lines; each line is one book snapshot:

  ```json
  {"time":"2025-06-01T00:00:06.452483203","ver_num":1,
   "raw":{"channel":"l2Book","data":{"coin":"BTC","time":1748736005738,
          "levels":[[{"px":"104594.0","sz":"4.59026","n":18}, ... 20 bids best->worst],
                    [{"px":"104595.0","sz":"0.04125","n":1}, ... 20 asks best->worst]]}}}
  ```

- This is the anonymous mirror that the registry row `hyperliquid_l2book_sol_hourly`
  (blocked: Hyperliquid's own bucket is requester-pays) asked for in its retry condition.

## License / rights

The registry entry `aws-public-blockchain.yaml` is `ManagedBy: Amazon Web Services`, has the
dataset-level field `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`
(MIT-0: "Permission is hereby granted, free of charge ... to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies ...", no attribution condition) and lists
`| Hyperliquid | Hyperliquid | s3://aws-public-blockchain/v1.1/hyperliquid/ |` in its dataset
table. The Hyperliquid folder is maintained by Hyperliquid (a provider folder under the
AWS-managed entry); the bucket contains no separate Hyperliquid license or terms object. This is
the same basis as the accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64` (AWS-maintained Ethereum
folder). `download.sh` re-fetches the yaml and LICENSE and re-checks these statements each run.

## Selection (scripts/discover.sh, resolved 2026-12-16)

- Window **2025-01-01 .. 2026-05-31** (516 days), where the l2Book cadence is steady at a
  median ~0.54-0.59 s (~5,900-6,600 snapshots per hour; files 0.4-2.4 MB).
  - Excluded before: 2023-2024 (different cadence / file sizes).
  - Excluded after: from 2026-06-15 12h the files shrink to ~0.5 MB, and from 2026-06-20 to
    ~0.22 MB (probed 2026-06-25 22h: 599 snapshots, median spacing 5.4 s); by 2026-11 only
    ~70 snapshots per hour. Different sampling regime, so not mixed in.
- 120 samples: sample `i` targets day `2025-01-01 + floor(i*516/120)` at hour `(7*i) mod 24`
  (every hour of day is used 5 times, except hour 13 used 4 times and hour 0 six times due to
  a fallback). If the object is missing or below 250,000 bytes, the next hours of the same
  day, then of the following days (up to +7), are tried. Whole days are missing upstream on
  2025-10-16 (partly), 2025-10-20..22 and 2025-11-19..22.
- Quiet hours compress to 0.4-0.6 MB but are complete (probed 2025-01-05 07h: 6,242 snapshots;
  2025-01-26 19h: 6,367), so the size prefilter stays low and the content checks below decide.
- Pins per object in `resources.tsv`: key, size, ETag (single-part, = MD5), S3 FULL_OBJECT
  SHA-256 (`x-amz-checksum-sha256`), Last-Modified. Total 138,962,596 bytes.

## Output

Two primary series, one sample per hourly file each (120 + 120 samples), identical layout:
for each snapshot in file order, the 20 bid levels best->worst followed by the 20 ask levels
best->worst (the native order of `levels`). Every snapshot has exactly 40 levels, so value
`k` of either series belongs to snapshot `k // 40`, level `k % 40`; no alignment helper is
needed.

| series | value | conversion |
| --- | --- | --- |
| `level_size_lots` | resting size at the level, 1e-5 BTC lots (BTC szDecimals = 5) | `sz` string `I.F` -> `I*100000 + int(F.ljust(5,'0'))`; > 5 decimals, 0, or > 2^32-1 fatal |
| `level_price_usd` | level price in USD | `px` string must be `<int>.0`; integer part |

Probed statistics (6 hours): sizes median 44k-122k lots, maximum 2.4M-12.9M lots, 42-61% of
values above 65,535; prices $59.7k-$109k in the probes (window roughly $60k-$126k); max order
count `n` 450. About 2% of consecutive snapshots are identical (the node logged an unchanged
book); they are kept as native records and counted in `ingest_stats.json`.

The per-level order count `n` is not emitted (it would be auxiliary at best).

The price series is a slowly drifting integer ladder (mostly +-1 steps within a side) and is
therefore very compressible; it is the genuine native price lattice and is kept as a second
primary series, with `level_size_lots` as the lead series. If the Strict v2 gate flags it, the
fallback is to drop it rather than pad it.

## Validation

- `download.sh`: license re-check; per object size, MD5 = ETag, SHA-256 = pin; then
  `scripts/l2book.py check`: full LZ4 decode (header and content xxHash32), every line
  `channel == "l2Book"`, `coin == "BTC"`, exactly 20+20 levels, bids strictly descending,
  asks strictly ascending, best bid < best ask, `n >= 1`, `data.time` non-decreasing
  except at most 20 backward steps of <= 1 s each (feed-reconnect replays; 20251106 h00 has one,
  -109 ms right after an 18.8 s gap; native file order is kept and the count is recorded as
  `time_inversions`) and within the file hour +-120 s, 2,500-7,600 snapshots (feed outages at normal cadence are kept, e.g. 20251110 h07 has 14 gaps of 8-135 s and 3,981 snapshots; the median-spacing bound is the cadence-regime guard), median spacing 450-700 ms, no snapshot
  whose 40 prices are all multiples of $10 (coarsened ladder). A file failing these checks is
  kept only as an unmarked `.part`; the run continues, lists every failing object, and exits 1.
- `build.sh`: re-checks size/SHA-256, re-runs the same checks, writes samples, the index
  (`stored uint32 min/max`, SHA-256, snapshot count, source key/SHA-256) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-derives both series with `decimal.Decimal` (independent of the build
  parser), compares the LZ4 output with the `lz4` CLI when installed, compares sample bytes,
  index fields, ladder layout, manifest totals and floors, and rejects degenerate samples
  (< 100 distinct sizes / < 40 distinct prices, or one value >= 80%).

## Decoder

`scripts/lz4frame.py` is a pure-stdlib LZ4 frame decoder (skippable frames, linked or
independent blocks, uncompressed blocks, block/content checksums, content size). It was
validated byte-exact against `lz4 -d` on 6 real hourly files during authoring, and
`scripts/selftest_lz4.py` checks it on embedded CLI-made frames (linked 64 KiB blocks with
block checksums and content size; overlapping matches; an uncompressed block; concatenated
and skippable frames) plus corruption cases. `scripts/selftest_l2book.py` checks the exact
size/price conversions and every rejection rule on a synthetic hour.

## Scripts

- `scripts/discover.sh` - one-off metadata resolution of `resources.tsv` (HEAD requests only).
- `download.sh`, `build.sh`, `verify.sh` - standard contract, `DATA_DIR` (default `.data`),
  logs under `$DATA_DIR/logs/hyperliquid_btc_l2book_level_size_price_u32/`.
