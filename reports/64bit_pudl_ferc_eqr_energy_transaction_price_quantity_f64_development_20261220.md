# PUDL FERC EQR ENERGY transaction price and quantity float64 development

## Outcome

Accepted `pudl_ferc_eqr_energy_transaction_price_quantity_f64`. It covers the per-transaction price ($/MWh) and transaction quantity (MWh) of every FERC Form 920 Electric Quarterly Report (EQR) row with product `ENERGY` and rate units `$/MWH`, for 2013Q3 and 2013Q4. One sample is one seller-quarter filing.

This is a new source for the corpus. No PUDL or FERC family exists locally or downstream. The nearest related families each describe a different process:
- `aemo_nem_dispatch_regional_rrp_f64`: a regional 5-minute clearing-price series
- `cepii_baci_hs17_exporter_trade_value_quantity_f64`: annual trade flows
- `hmlr_ppd_residential_sale_price_gbp_u32`: house prices

Strict v2 verdict is OK. The nearest fdist is 0.2205 for price and 0.2282 for quantity, with no redundant, sibling-clone, fill or interleave flags.

## Source and rights

- **Source:** the Catalyst Cooperative PUDL bucket, `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/ferceqr/core_ferceqr__transactions/<q>.parquet`. Access is anonymous; the bucket is not requester-pays.
- **2013q3:** 323,635,430 B, ETag `d682008dd1c8ee51145d2f66e0bd3d8b`, 17,295,315 rows, 138 row groups, footer SHA-256 `cec1df21…998e`.
- **2013q4:** 314,982,044 B, ETag `716a2f308788771a2869478d5739877b`, 16,750,584 rows, 134 row groups, footer SHA-256 `1c50dcb4…29c4`.
- **Writer:** parquet-cpp-arrow 24.0.0, ZSTD, 28 columns.
- **License:** CC-BY-4.0. `datapackage.json` (PUDL ferceqr 2026.11.1.dev32) declares it at package level and on the `core_ferceqr__transactions` resource itself. The source block lists the raw FERC filings as `other-pd` (U.S. Government Works). `download.sh` re-checks both license entries and the five field types on every run.
- **Personal data:** none. Only company identifiers (CIDs) appear, and only in file names and the index. Seller and customer names, contracts and locations are never fetched.

## Shape and conversion

- **Acquisition:** per quarter, the footer plus five column chunks per row group are range-fetched: seller CID, product_name, rate_units, price and transaction_quantity. That is 169,494,949 bytes in total (168,557,420 chunk bytes + 937,529 footer bytes). Every response must carry the pinned ETag and object size.
- **Decoding:** a pure-stdlib Parquet reader (`eqrpq.py`, extended from the accepted `ethpq.py`) handles Thrift compact, ZSTD via `compression.zstd`, RLE/bit-packed definition levels, and PLAIN dictionaries with RLE_DICTIONARY v1 pages. The real files contain only dictionary pages and RLE_DICTIONARY v1 data pages.
- **Filter:** an exact byte match on `ENERGY` and `$/MWH`. This excludes 20 other products and 15 other rate units.
- **Grouping:** rows are grouped by `seller_company_id_ferc` within each quarter, preserving file order.
  - Non-contiguous sellers (4 in 2013q3, 3 in 2013q4, all D-prefixed) have only their own runs joined.
- **Drops:**
  - rows with a null seller: 39,626 in 2013q3 and 68,066 in 2013q4
  - filings with fewer than 1,000 rows: 587 filings (61,234 rows) and 615 filings (60,645 rows)
  - filings with a constant price or quantity: 5 and 6
  - null or non-finite price or quantity: 0 rows in both quarters
- **Values:** Parquet DOUBLE is copied bit-exactly to little-endian float64. There is no clipping, and as-reported outliers are kept and counted in `ingest_stats.json`.

## Accepted output

| | 2013q3 | 2013q4 |
|---|---|---|
| ENERGY/$/MWH rows | 10,979,271 | 10,902,286 |
| sellers with such rows | 1,173 | 1,182 |
| filings kept | 581 | 561 |
| rows kept | 10,868,821 | 10,764,747 |

- **Samples:** 1,142 per series (`price`, `transaction_quantity`), with identical boundaries.
- **Size:** 21,633,568 values and 173,068,544 bytes per series; 43,267,136 values and 346,137,088 bytes in total.
- **Values per filing:** min 1,004, median 4,390, max 992,621.
- **Price, 2013q3:**
  - 0.1/50/99.9% quantiles: −40.91 / 33.68 / 516.15 $/MWh
  - 1,182,646 distinct values
  - 8.9% float32-exact. The manifest's "~3%" is understated, but float64 is still clearly the native width.
- **Quantity, 2013q3:**
  - quantiles: −313 / 4 / 3,969 MWh
  - 492,013 distinct values
  - 39.7% integral, 42% float32-exact

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I re-ran it; exit 0 in 33 s. It re-derives every filing with an independent counting-sort grouping, matches build byte for byte, and checks index min/max and SHA-256 plus the manifest totals.
- **build.sh is local:** no network imports or calls in build, verify or the scripts.
- **Decoder correctness:** I decoded all 1,360 needed chunks and compared them with the writer's own footer Statistics: 0 mismatches in null_count, DOUBLE min/max or BYTE_ARRAY min/max. All observed product and rate-unit values are listed.
- **Bytes:**
  - No NaN, −0.0 or subnormals.
  - Price outliers above 2,000 $/MWh are under 1% of rows in every filing.
  - Within-filing repetition is natural contract shaping (weekly and daily schedules); no filing is a whole-sample k-fold copy, so PUDL's duplicate-key warning does not show up as duplicated blocks.
  - 3 affiliate filing pairs are byte-identical in both series and 2 pairs share only price: 8 hash groups, 0.35% of files. I judged this immaterial and did not request a repair.
- **Rights:** I read the downloaded `datapackage.json` license entries directly.
- **Novelty:**
  - `novelty.py --terms` found only this candidate (other hits are false positives on "surFERColorLUT").
  - The `--type`, `--instrument` and `--archive` checks returned 0.
  - `--url` crashes on an unrelated registry URL (IPv6 parse error), so I grepped the manifests, registry and ledger for catalyst.coop, pudl and ferc myself: none.
