# ONS CPI/RPI local price quotes: food, catering, alcohol and tobacco, pence, uint16

Shop-level price quotes that Office for National Statistics field collectors
record every month for the UK Consumer Prices Index and Retail Prices Index,
restricted to the consumables item groups and stored as exact integer pence.
One little-endian `uint16` sample per collection month, 2010-01 .. 2026-11
(193 months).

- Source: <https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/consumerpriceindicescpiandretailpricesindexrpiitemindicesandpricequotes>
- Licence: Open Government Licence v3.0 (dataset page JSON-LD `"license"`
  and ONS footer; re-checked by `download.sh`).
- Series: `price_quote_pence_u16`, `samples/<id>/price_quote_pence_u16/<YYYYMM>.bin`.

## What is collected

Each ONS price-quote file lists every quote collected for one index month
(QUOTE_DATE), one row per item x shop: item id, validity flag, shop code,
PRICE in GBP, stratum/region/shop-type codes, base prices and price relatives.
This recipe keeps only the `PRICE` column, as pence, for rows whose item id
starts with:

| prefix | RPI group | COICOP classes (2024 ONS framework) |
|---|---|---|
| 21 | food | 01.1.1-01.1.9 food, 01.2.1-01.2.2 non-alcoholic drinks |
| 22 | catering | 11.1.1 restaurants/cafes/takeaways, 11.1.2 canteens |
| 31 | alcoholic drink | 02.1.1-02.1.3 spirits/wine/beer (off-sales), 11.1.1 (pub on-sales), 2 items 01.2.2 |
| 32 | tobacco | 02.2.0 |

The build re-derives this table from the pinned classification framework CSV
and fails if any of these prefixes maps outside COICOP divisions 01, 02 and 11.

### Why only these groups

All other groups (41-44 housing and household goods, 51-52 clothing and
personal goods, 61-64 travel and leisure) contain furniture, appliances,
clothing, jewellery, cars and package holidays with prices up to about
£15,200: they overflow `uint16` (max £655.35) and are a different price
regime (two to five orders of magnitude, coarser rounding). RPI sections 2
and 3 are the everyday-purchase consumables whose quotes sit in 10p-£60
(maximum seen: £295 for one spirits item in 2010). Every kept quote fits
`uint16` and the build asserts it.

### Population and gaps

| source files | months |
|---|---|
| `pricequote2010.zip` .. `pricequote2014.zip` (4 quarterly CSVs each) | 2010-01 .. 2014-12 |
| `upload-pricequote2015q1.csv` .. `2016q4.csv` | 2015-01 .. 2016-12 |
| `pricequote201703to201711.zip` (nested monthly zips) | 2017-03 .. 2017-11 |
| `pricequote201712.zip` .. `pricequote201811.zip` | 2017-12 .. 2018-11 |
| `upload-pricequotes201812.csv`, `201908` .. `202611` monthly CSVs | 2018-12, 2019-08 .. 2026-11 |

Not realized, because ONS does not publish them as CSV/ZIP on the page:
2017-01, 2017-02, 2019-01 .. 2019-07 (absent), and 2025-04 (only an `.xlsx`,
deliberately skipped). Quarterly and yearly files are split into months by
QUOTE_DATE. Each month must come from exactly one CSV, and the realized month
list must equal the 193 declared months in `sources.tsv`.

Composition change: from 2026-02 the files use a `CS_ID`-only schema and no
longer contain groceries (21) or tobacco (32), because ONS moved groceries to
scanner data (verified in the 2026-11 file; per-month group counts are in
the index field `kept_by_prefix`). The 2026-02 ..
2026-11 months therefore hold only catering and alcohol quotes (about 10k per month against
about 45-60k before). The quantity, unit, lattice and collection process are
unchanged.

## Conversion and missing values

- Header names are stripped and upper-cased (2014-2015 files pad them, and
  2010-2016 files use lower case).
- Item id = `ITEM_ID` when that column exists, otherwise `CS_ID`. 2025 files
  carry both (as does 2026-01), and their food rows have a non-numeric `CS_ID`
  (`CP...`), which is why `ITEM_ID` wins. Files from 2026-02 carry only `CS_ID`, and a non-numeric
  `CS_ID` there is fatal.
- `PRICE` -> `Decimal` -> exactly `PRICE*100` -> `uint16` LE. No rounding.
- Dropped and counted per month:
  - empty PRICE;
  - `PRICE == 0`, the ONS invalid/missing-quote placeholder (about 5-15% of
    rows, more in 2020);
  - prices off the 1p lattice, such as multibuy unit prices (`4.754`) and
    float-export artefacts (`16.04999`). This is fatal above 0.1% of a
    month's kept nonzero quotes, except in 2020-08 .. 2021-09 (cap 5%).
    In those months ONS files carry computed 3-decimal catering prices
    (e.g. `PUB -HOT MEAL` 4.594 against base price 5.05): 3.4% of quotes in
    2020-08 (Eat Out to Help Out), then 0.11-0.71% per month during the
    reduced hospitality VAT period. These are effective prices, not shelf
    prices, and are dropped like any off-lattice value. Outside the window
    the rate is below 0.05%.
- Fatal: a negative price, more than 65535 pence, fewer than 1,000 values or
  fewer than 10 distinct values in a month, or malformed rows above 0.01%.
- Validity flags are not used: nonzero quotes that ONS flags invalid for
  index purposes are still observed prices. 1p quotes are kept (e.g. "PRIMARY
  SCHOOL- FIXED CHARGE", i.e. free school meals, flagged valid).
- Order: within a month, rows keep source file order. ONS sorts mostly by
  item, then stratum/shop. 2025+ files are sorted by `CS_ID`, and some 2010
  quarters are only partly item-sorted. `filtered/<id>/members.jsonl` records
  the item-order inversions of every CSV.

## Download notes

- `sources.tsv` pins 114 paths scraped from the page's `file?uri=` links on
  2026-12-20. The names are irregular (`upload-202005pricequotes.csv`,
  `...201912v1.csv`, `...2021051.csv`), so nothing is templated. Each pin is
  the file's SHA-1, which ONS serves as its ETag (confirmed against two full
  downloads).
- The ONS endpoint sends no Content-Length and ignores Range requests. Files
  are therefore fetched whole and sequentially, with a pause between files,
  and a failed transfer restarts its file. Sizes and sha256 are recorded at
  download time in `downloads/<id>/sizes.tsv` and `SHA256SUMS`.
- HTML responses (ONS "Page not found", Cloudflare challenge) are rejected
  with a clear error and never bypassed. The download totals about 1.7 GB.

## Scope and size

Realized: 193 samples, 9,645,865 quotes, 19,291,730 bytes (median 48,587
quotes per month), from 1,661,239,623 bytes of price-quote files. Kept by
group: 21 food 6,364,855; 22 catering 1,393,606; 31 alcohol 1,698,221;
32 tobacco 189,183. Dropped: 805,944 zero, 4,080 off-lattice, 0 empty.
Range 1p .. 29,500p (£295). The
kept-to-download ratio is about 1%, because these groups are about a third of
each file's rows and PRICE is one of 20+ columns. No leaner public form of
the microdata exists.
