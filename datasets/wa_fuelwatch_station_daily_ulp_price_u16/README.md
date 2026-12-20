# wa_fuelwatch_station_daily_ulp_price_u16

Per-station daily posted retail **unleaded (ULP)** price histories from
Western Australia's FuelWatch scheme, January 2001 to November 2026, as uint16
**tenths of an Australian cent per litre** (184.9 c/L -> 1849). One sample = one
service station's whole history of reported days.

## Source and licence

- Data: FuelWatch historic monthly retail price CSVs, published by the WA
  Department of Energy, Mines, Industry Regulation and Safety (DEMIRS). They are
  listed by `https://www.fuelwatch.wa.gov.au/api/report/monthly-retail-prices`
  (JSON list of `fileName`, `bytes`, `url`) and served from
  `https://warsydprdstafuelwatch.blob.core.windows.net/historical-reports/`.
- Licence: CC BY 4.0. The data.wa.gov.au catalogue record
  `fuelwatch-historic-fuel-prices` (CKAN `package_show`) has
  `license_id = cc-by`, "Creative Commons Attribution 4.0". `download.sh`
  re-checks it and keeps `ckan_package.json`.
- Attribution: FuelWatch Historic Fuel Prices, DEMIRS (Western Australia), CC BY 4.0.

## Scope (pinned)

`sources.tsv` pins the 311 complete monthly files, `FuelWatchRetail-01-2001.csv`
to `FuelWatchRetail-11-2026.csv`, with byte sizes taken from the list API on
2026-12-19. Together they total 2,389,975,488 bytes. The live current-month file
(12-2026), which is updated daily, is excluded. `download.sh` re-fetches the
list API and aborts if any pinned file is missing, resized or relocated.

## Material

Under the WA 24-hour rule, each station notifies FuelWatch of tomorrow's price
by 2 pm and must hold it for the whole day. The CSV row
`PUBLISH_DATE, TRADING_NAME, BRAND_DESCRIPTION, PRODUCT_DESCRIPTION,
PRODUCT_PRICE, ADDRESS, LOCATION, POSTCODE, AREA_DESCRIPTION,
REGION_DESCRIPTION` is that notification. Prices sit on a 0.1 c/L lattice:
older files use one decimal (`98.9`) and recent files two decimals whose second
digit is always 0 (`242.90`). Perth metro stations follow the weekly Edgeworth
cycle (a sharp restoration, then gradual undercutting); regional stations show
flatter step changes.

Only `ULP` is collected. The other products (PULP, 98 RON, LRP, Diesel,
Brand Diesel, B20, LPG, E85) are different products. PULP and 98 RON are
largely offsets of ULP. Diesel is split between the labels `Diesel` and
`Brand Diesel` from about 2015 onward, so it would not form one coherent
per-station series.

## Station key and rules

There is no station id upstream. Each key is ADDRESS|LOCATION|POSTCODE, with
every part stripped, its whitespace collapsed and upper-cased. Histories are
never spliced across keys: when an address is edited (seen for
"53 Mile Roadhouse", 31 -> 5713 South Western Hwy), a new key starts.

Build and verify apply the same rules:

- Rows for the same key and day with one distinct price collapse to one value.
  Days with conflicting prices are dropped, not resolved.
- A key is excluded if more than 5% of its days conflict, if it has fewer than
  365 reported days, if it has fewer than 10 distinct values, or if its
  (dates, values) history is identical to an earlier key's (a double listing).
- The 365-day minimum is a documented history rule against fragments left by
  address edits and short-lived listings. The unfiltered census (every key, with
  its length and exclusion reasons) is kept in
  `filtered/<id>/station_census.jsonl` and `build_summary.json`, which also
  reports the median over all keys.
- These conditions are fatal: a kept median below 1,000 values, fewer than 50
  kept stations, malformed rows above 0.01%, off-lattice ULP prices above 0.01%,
  conflicting key-days above 1%, a value that exceeds uint16, or an unknown date
  format.
- Missing days are not filled. The date runs of each sample are in
  `filtered/<id>/date_runs.jsonl`, and the index carries `first_date`,
  `last_date`, `span_days` and `gap_runs`.

## Output

- `samples/<id>/station_daily_ulp_price_tenth_cent_u16/<POSTCODE>_<sha1(key)[:12]>.bin`:
  raw little-endian uint16 values.
- `index/<id>/samples.jsonl`: the standard fields plus station key, latest
  trading name, dates, min/max, distinct count and sha256.

Realized (build of 2026-12-19): 311 files, 22,658,089 rows, 5,784,757 ULP rows
(2 empty prices dropped, 0 off-lattice, 0 rows outside their file month).
1,306 station keys: unfiltered census median 3,279.5 days, 916 keys with
1,000 or more days. Exclusions (a key can have more than one reason): 302 below
365 days, 117 with fewer than 10 distinct values, 6 with more than 5%
conflicting days. 8,471 conflicting key-days were dropped (0.15%). Kept:
**994 samples, 5,680,560 values, 11,361,120 bytes**. Lengths: median 5,886.5,
minimum 366, maximum 9,463 values. Strict v2 (`zlsim.py gate`) returns STRONG.
The nearest neighbour is `noaa_rstn_sagamore_hill_rsp_1s_flux_i16` at fdist
0.591, with no sibling clones. Best ratio is 8.70 (`zl.delta_int`).

Some separate stations have near-identical histories, as found by a post-build
check of same-postcode pairs. The extreme case is the BP Baldivis
Northbound/Southbound twin travel centres: 99.9% of 4,008 days are equal.
Other cases include Ampol Forrest Hwy North/South and regional towns where
competitors match prices. 29 pairs agree on more than 90% of their overlapping
days. These are distinct premises with real price-matching behaviour, not double
listings, so they are kept. Only byte-identical (dates, values) histories are
dropped.
The download/kept ratio is poor (about 2.4 GB of CSV for about 12 MB of ULP
values), because the monthly CSVs are the only bulk historical source and they
carry every product.

## Scripts

- `download.sh`: checks the licence and the list, then fetches each pinned CSV
  resumably (`curl -C -`, stall abort, no `--max-time`) and runs
  `fuelwatch.py validate` on it (pinned size, header, at least 10,000 rows, at
  least 99% of ULP prices on the lattice, dominant month equal to the file
  month). It writes `SHA256SUMS`.
- `build.sh` -> `scripts/fuelwatch.py build`.
- `verify.sh` -> `scripts/verify_fuelwatch.py`. This is an independent
  re-derivation: it uses `csv.DictReader`, `strptime`, integer string arithmetic
  for prices and a different grouping layout. It byte-compares every sample and
  re-checks the index fields and the manifest totals.

Logs go to `.data/logs/wa_fuelwatch_station_daily_ulp_price_u16/`.
