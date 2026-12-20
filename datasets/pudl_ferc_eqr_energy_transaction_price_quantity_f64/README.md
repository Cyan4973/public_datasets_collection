# pudl_ferc_eqr_energy_transaction_price_quantity_f64

FERC Form 920 Electric Quarterly Report (EQR) transactions, as published by
Catalyst Cooperative's PUDL project (CC-BY-4.0): the per-transaction **price**
($/MWh) and **transaction_quantity** (MWh) of every wholesale `ENERGY` sale
priced in `$/MWH`, in 2013Q3 and 2013Q4. Each sample is one seller-quarter
filing (all of one selling company's ENERGY/$/MWH transaction rows in that
quarter, in file order). The two primary series share the same sample
boundaries. Values are native Parquet DOUBLE, copied bit-exactly to
little-endian float64.

## Source

- Bucket: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/ferceqr/`
  (anonymous, not requester-pays), `core_ferceqr__transactions/<YYYY>q<N>.parquet`
  for 2013q3 to 2026q3. The files come from parquet-cpp-arrow 24.0.0 with ZSTD and 28 columns.
- Pinned objects (`resources.tsv`, resolved by `discover.sh` on 2026-12-19):
  - 2013q3: 323,635,430 B, ETag `d682008d…`, 17,295,315 rows, 138 row groups
  - 2013q4: 314,982,044 B, ETag `716a2f30…`, 16,750,584 rows, 134 row groups
- PUDL republishes `ferceqr/` in place, without versioning. Every range response must
  carry the pinned ETag and object size, so a replaced object fails loudly.
  If that happens, re-run `discover.sh`, review the new rows and rebuild.
- License: the `datapackage.json` names CC-BY-4.0 at package level and on
  the `core_ferceqr__transactions` resource. `download.sh` re-checks this
  on every run. The underlying data are FERC public filings.

## Acquisition (`download.sh`)

Only five column chunks per row group are range-fetched: `seller_company_id_ferc`,
`product_name`, `rate_units`, `price` and `transaction_quantity`. That is about 169 MB in total,
about 1/4 of the two objects. Each quarter is fully decoded and checked
(`scripts/eqr.py check-quarter`) before it is marked `.complete`. Re-runs resume
per chunk.

## Decode

`scripts/eqrpq.py` is a pure-stdlib Parquet reader derived from the accepted
`awsbc_eth_tx_eip1559_fee_bids_wei_i64/scripts/ethpq.py`. It adds:
- ZSTD (codec 6), decoded with Python 3.14 `compression.zstd`
- DOUBLE values
- PLAIN BYTE_ARRAY values and dictionaries

It also handles RLE/bit-packed definition levels (nulls), dictionary fallback to PLAIN
pages, and DATA_PAGE_V2. Every chunk must reproduce the footer's `num_values`,
`total_compressed_size` and `total_uncompressed_size`.
`scripts/selftest_eqrpq.py` exercises all of these paths, plus corrupted-chunk
rejection, on synthetic chunks. It runs before every download, build and verify.

## Filtering and sample policy

- Rows are kept when `product_name == b'ENERGY'` and `rate_units == b'$/MWH'`, compared as exact bytes.
  This excludes ENERGY in FLAT RATE, $/KWH, CENTS/KWH and $/MW-MO. It also excludes every other
  product: capacity, uplift, ancillary services, energy imbalance, booked-out power and so on.
- Rows with a null seller are dropped (39,626 in 2013q3), because they cannot be attributed to a filing.
  Rows with a null or non-finite price or quantity are dropped from both series (0 in both quarters; 68,066 null-seller rows in 2013q4).
- Rows are grouped by `seller_company_id_ferc` within a quarter, in file order. The
  files are contiguous per seller almost everywhere. In 2013q3, 4 kept D-prefixed
  CIDs appear in 2 to 7 runs; their own runs are joined in file order. Different
  sellers are never concatenated.
- Filings with fewer than 1,000 kept rows are dropped, not merged (587 sellers and 61,234 rows
  in 2013q3). Filings with a constant price or quantity are also dropped as degenerate
  (5 in 2013q3).
- There is no value clipping. As-reported outliers stay: in 2013q3, 544 rows in 21 filings
  have |price| > 10,000 $/MWh, and they look like filer misreports.
  `ingest_stats.json` holds the per-quarter counts.
- Excluded columns: `standardized_*` (derived) and `total_transaction_charge` (= q*p + transmission).

## Output

- `samples/<id>/price/<quarter>_<CID>.f64` and
  `samples/<id>/transaction_quantity/<quarter>_<CID>.f64`, raw little-endian float64.
- `index/<id>/samples.jsonl` has one row per sample, with stored-float64 min/max and SHA-256.
- `filtered/<id>/ingest_stats.json` records per-quarter row and drop counts, non-contiguous
  sellers, constant filings and outlier counts.

Realized (build of 2013q3 + 2013q4): 1,142 filings per series (581 + 561),
21,633,568 values and 173,068,544 bytes per series (346,137,088 primary bytes),
median 4,390 values per filing. 2013q4 drops 615 small filings and 6 constant
filings; 3 D-prefixed sellers are non-contiguous. The data pages are dictionary
pages plus RLE_DICTIONARY v1 data pages only; no PLAIN-fallback or v2 pages occur.
Only 4 of 2,284 samples have one value making up >= 80% of the sample (1 price,
3 quantity). Median top-value share: 0.3% for price, 6% for quantity.

## Scripts

| script | role |
|---|---|
| `discover.sh` | maintenance: re-resolve `resources.tsv` (HEAD + footer ranges) |
| `download.sh` | license evidence, pinned footer + column-chunk ranges, per-quarter validation |
| `build.sh` | local decode, filter, grouping and sample/index/stats emission |
| `verify.sh` | independent re-derivation (flat arrays + counting sort), byte/index/manifest/floor checks |
