# ONS CPI/RPI local price quotes (consumables, pence, uint16) development

## Outcome

Accepted `ons_cpi_local_price_quotes_consumables_pence_u16`: these are the shop-level retail price quotes that ONS field collectors record each month for the UK CPI and RPI. They are restricted to item-id groups 21 (food and non-alcoholic drinks), 22 (catering), 31 (alcoholic drink) and 32 (tobacco), and stored as exact integer pence in little-endian `uint16`, one sample per collection month.

This is the first local family of multi-product consumer shelf and menu prices. The nearest accepted price families are `wa_fuelwatch_station_daily_ulp_price_u16`, one fuel product with slowly varying station series, and `hmlr_ppd_residential_sale_price_gbp_u32`, house prices. Strict v2 measured the recipe as OK: the nearest family is `nasa_pds_juno_mwr_perijove_receiver_counts_u16`, at fdist 0.314, d_bf 3.8% and c_top3 7.7%, with no clone. Novelty kind: new_source.

## Source and rights

- Source: ONS dataset page "Consumer price inflation item indices and price quotes" (now titled "... consumption segment indices and price quotes"), `https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/consumerpriceindicescpiandretailpricesindexrpiitemindicesandpricequotes`.
- Files: 114 pinned price-quote files. These are 5 yearly zips (2010-2014), 8 quarterly CSVs (2015-2016), the nested 2017-03..11 zip, 12 monthly zips (2017-12..2018-11) and 88 monthly CSVs (2018-12, 2019-08..2026-11 except 2025-04). Each is pinned by SHA-1, which ONS serves as its ETag. Total 1,661,239,623 bytes.
- Classification evidence: the 2024 CPI classification framework CSV (SHA-1 `e5bd3ef7a773ac824f5de4c9ee6d4dad6beb4da8`).
- License: Open Government Licence v3.0. The page JSON-LD carries `"license": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"`, and the ONS footer reads "All content is available under the Open Government Licence v3.0, except where otherwise stated". No exception is stated for these files. `download.sh` re-checks both the licence and the presence of every pinned link on each run.
- No personal data: shop codes are anonymised and are not emitted.

## Shape and conversion

- Natural record: one ONS monthly local price collection (QUOTE_DATE month). Yearly and quarterly files are split by QUOTE_DATE, and each month must come from exactly one CSV member.
- Rows stay in source file order: mostly item, then stratum/shop. 2025+ files are sorted by CS_ID, and 2010 q2-q4 are only partly item-sorted. Inversion counts are recorded in `filtered/<id>/members.jsonl`.
- Item id is `ITEM_ID` when present, else `CS_ID` (CS_ID-only files from 2026-02). The build re-derives the prefix-to-COICOP mapping from the pinned framework and asserts that all four prefixes map into divisions 01, 02 and 11.
- The conversion is exactly `PRICE * 100` (Decimal). Off-lattice prices are dropped, never rounded. The off-lattice cap is 0.1% of a month's nonzero kept quotes. It is 5% in 2020-08..2021-09, when ONS files carry computed 3-decimal catering prices during Eat Out to Help Out and the reduced hospitality VAT period (3.37% in 2020-08, 0.05-0.71% in the other window months).
- Groups 41-64 (household goods, clothing, travel and leisure) are excluded. They reach about £15,200, overflow `uint16` and form a different price regime.
- Composition change: from 2026-02 ONS moved groceries to scanner data. Those 10 months hold only catering and alcohol quotes (36 items, about 9.8k values each), with the same unit, lattice and process.

## Accepted output

- Samples: 193 (2010-01 .. 2026-11; not published as CSV/ZIP: 2017-01/02, 2019-01..07, 2025-04 xlsx only)
- Primary values: 9,645,865
- Primary bytes: 19,291,730
- Sample size: min 9,742, median 48,587, max 62,357 values
- Kept by group: 21 food 6,364,855; 22 catering 1,393,606; 31 alcohol 1,698,221; 32 tobacco 189,183
- Dropped: 805,944 `PRICE == 0` placeholders, 4,080 off-lattice, 0 empty, 0 malformed
- Value range: 1 .. 29,500 pence. 42% of values are >= 256, and fewer than 0.001% exceed 10,000.
- Aggregate SHA-256 of the samples concatenated in month order: `1dc7297b3039151dba465bb6b878dad885bd6ba67c3c6311e452707bbbaadd8c`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: verify OK, 0 errors. It byte-compares all 193 samples against an independent csv.DictReader and integer-string re-derivation, and re-checks index fields, off-lattice counts and caps, and manifest totals.
- Independent re-derivation with float rounding from the raw CSVs for 2023-11 (ITEM_ID schema), 2025-08 (ITEM_ID+CS_ID schema) and 2026-11 (CS_ID-only schema): exact match with the stored bytes.
- Off-lattice window: in the raw 2020-08 file, the 1,856 dropped rows are catering and on-sales items with computed prices, for example PUB HOT MEAL 3.701 against base 5.05. 2021-10 has 0. Outside the window the maximum rate is 0.051%.
- Distribution: per-year p10/p50/p90 move smoothly with inflation (59/195/725 in 2010-01, 79/250/1,256 in 2026). Pence endings are 00 13.9%, 50 8.4%, 99 5.2%. The high tail (29,500 = £295, item 310314, 2010-2012) is a repeated real source value with validity 3/4. Consecutive months share 41-57% xz cross-gain (sticky panel prices), but none are duplicates.
- Scope: the stored dataset page links 115 price-quote files. All 114 pins are present, and only the 2025-04 xlsx is left out (documented).
- Rights: JSON-LD licence and footer confirmed in the stored page; no credentials in any script; build and verify make no network calls.
- Novelty: `novelty.py --terms` matched only this candidate itself, in staging and the ledger. `--type/--instrument/--archive` returned 0 matches each. `--url` crashed on a malformed URL belonging to another recipe, so I grepped `datasets/`, `attempts/` and the audit for `ons.gov.uk` by hand: no match. No 16-bit downstream retail-price family exists.
