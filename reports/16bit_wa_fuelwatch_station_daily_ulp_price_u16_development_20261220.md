# WA FuelWatch per-station daily ULP price uint16 development

## Outcome

Accepted `wa_fuelwatch_station_daily_ulp_price_u16`. The source is the 311 complete monthly FuelWatch retail price CSVs published by the Western Australian Department of Energy, Mines, Industry Regulation and Safety (DEMIRS).

Each sample is one service station's complete history of the daily unleaded (ULP) pump price it posted. Under the WA 24-hour rule, a station notifies FuelWatch of the next day's price and must then hold it for the whole day. These are the first per-station retail posted fuel prices in the corpus. The only existing fuel or petroleum price families are EIA national benchmark spot and barrel prices at 64 bits. The only other station-level fuel-price candidate, the French Gazole recipe, is deferred, comes from a different source and logs price-change events rather than daily postings.

Novelty is a **new quantity**, not a new modality: other price series already exist at other widths.

## Source and rights

- Source: list API `https://www.fuelwatch.wa.gov.au/api/report/monthly-retail-prices`. It points to `https://warsydprdstafuelwatch.blob.core.windows.net/historical-reports/FuelWatchRetail-MM-YYYY.csv`.
- Pinned files: 311 (01-2001 to 11-2026), 2,389,975,488 bytes. Names and sizes are in `sources.tsv`. The live 12-2026 file is excluded. `download.sh` re-validates the list API and records per-file SHA-256 in `SHA256SUMS`.
- License: CC BY 4.0. The data.wa.gov.au CKAN `package_show` for `fuelwatch-historic-fuel-prices` returns `license_id = cc-by` ("Creative Commons Attribution 4.0") and `has_additional_licensing_options = False`; the organization is DEMIRS. Its single resource is the FuelWatch historic page that serves these files. `download.sh` re-asserts the licence and keeps `ckan_package.json`.
- Access: anonymous HTTPS, no credentials. The records are business premises and posted prices; there is no personal data.

## Shape and conversion

- Rows: only `PRODUCT_DESCRIPTION == 'ULP'` rows are used. `PRODUCT_PRICE` (c/L, one decimal in old files, two decimals with a zero second digit in recent files) is stored exactly as price × 10 in tenths of a cent per litre (184.9 → 1849), with no offset or rescale.
- Station key: there is no upstream station id. The key is ADDRESS|LOCATION|POSTCODE, normalized, and histories are never spliced across keys.
- Days: identical same-day rows collapse to one value, days with conflicting prices are dropped, and missing days are not filled. Date runs are kept in `filtered/<id>/date_runs.jsonl`, and the index carries `first_date`, `last_date` and `gap_runs`.
- Station rules: a key needs at least 365 reported days, at least 10 distinct values and at most 5% conflicting days. Byte-identical (dates, values) histories would be dropped; none occurred.
- Excluded products: PULP, 98 RON (offsets of ULP), Diesel/Brand Diesel (label split around 2015), LPG, LRP, E85, B20, E10 and P100.

## Accepted output

- Input: 311 files, one header variant, 22,658,089 rows, 5,784,757 ULP rows. 2 empty prices were dropped, with 0 off-lattice prices and 0 rows outside their file month.
- Census: 1,306 station keys. The unfiltered median is 3,279.5 days and 916 keys have at least 1,000 days.
- Exclusions (a key can have more than one reason): 302 keys below 365 days, 117 with fewer than 10 distinct values, 6 with more than 5% conflicting days. 8,471 conflicting key-days were dropped (0.15%).
- Primary samples: 994
- Primary values: 5,680,560
- Primary bytes: 11,361,120
- Minimum sample: 366 values
- Median sample: 5,886.5 values
- Maximum sample: 9,463 values
- Value range: 739..2,999 (73.9 to 299.9 c/L)
- Strict v2: STRONG. The nearest family is `noaa_rstn_sagamore_hill_rsp_1s_flux_i16` (fdist 0.591). Best ratio is 8.70 (`zl.delta_int`) and gap_pct is -5.86. There are no redundant series, sibling clones, fill warnings or interleave warnings.

Known caveats:

- An address edit splits one station into two keys. The fragments do not overlap in time and are not spliced.
- 15 of 4,003 same-postcode pairs agree on at least 98% of overlapping days. These are distinct premises that genuinely match prices, for example the BP Baldivis northbound and southbound twin travel centres.
- About 2.4 GB of CSV is downloaded to keep about 11.4 MB. This is the full ULP population, not an aggregate, and no leaner bulk historical source exists.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` and it reported failures=0. It is an independent re-derivation using `csv.DictReader`, `strptime` and integer string arithmetic for prices instead of Decimal, and it byte-compares all 994 samples, the index fields and the manifest totals.
- **Raw rows:** I grepped the raw CSVs and they match the decoded samples: BP Connect Ascot 03/01/2001 79.9 → 799 and 04/01/2001 79.5 → 795; 30/11/2026 189.90 → 1899; Northcliffe 225.90 → 2259.
- **Byte statistics:** mode share is 0.08. Distinct values per sample range 11..767. Every last digit 0-9 occurs in all eras, so the 0.1 c/L lattice is genuinely used. The metro Edgeworth sawtooth and the regional flat steps both show in the samples.
- **Station identity:** kept keys have at most 0.15% conflicting days and at most 5.1% duplicate-row days, so no kept key merges concurrent stations.
- **Licence:** I opened `ckan_package.json` and confirmed `license_id` cc-by and that its resource covers the FuelWatch historic files.
- **Scripts:** `build.sh` makes no network calls, and no script contains credential patterns.
- **Novelty:** `novelty.py` with the URLs, terms, type, instrument and archive found no prior FuelWatch or retail fuel-price family. The vocabulary shows existing price modalities (EIA, Binance, AEMO, HMLR), so I labelled the novelty `new_quantity` instead of the card's `new_modality`.
