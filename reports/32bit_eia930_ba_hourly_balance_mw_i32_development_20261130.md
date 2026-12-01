# EIA-930 balancing-authority hourly demand and net generation int32 development

## Outcome

`eia930_ba_hourly_balance_mw_i32` is accepted after one repair cycle.

The family holds the raw hourly operating values that U.S. balancing authorities report on Form EIA-930: Demand (MW) and Net Generation (MW), as integer megawatts stored as little-endian int32. It is the corpus's first system-level grid-operations family. The existing energy families are household, appliance and client metering (`energy_load_series`), AEMO market prices, grid frequency, PMU phasors and ERCOT wind forecasts.

The first build also emitted Total Interchange (TI), and the judge requested a repair, which removed it:
- 92 TI samples were byte-identical to the same BA-half's Net Generation sample (generation-only BAs).
- Only 57 of 5,815,658 TI values left the int16 range.
- NG − D == TI exactly on a median 99.9% of hours.

The repair also added a whole-recipe sha256 uniqueness check to verify.

## Source and rights

- Source: U.S. EIA Hourly Electric Grid Monitor, `https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_<YYYY>_<Jan_Jun|Jul_Dec>.csv`.
- Scope: all 22 complete half-years, `2015_Jul_Dec` to `2026_Jan_Jun`.
  - `2015_Jan_Jun` is a soft-404, because EIA-930 began in July 2015.
  - `2026_Jul_Dec` is still being filled and is excluded.
- Downloaded: 22 files, 30,287,937 to 48,256,021 bytes each, about 0.89 GB in total. Every file had Last-Modified 2026-11-30.
- Pinning: EIA reissues these files with revisions, so they are not pinned by hash. `download.sh` instead validates each file's content:
  - required header columns
  - 100k to 1.5M rows
  - 30 to 150 BAs
  - Data Date within the declared months
  - integer demand cells

  It records bytes, md5 and Last-Modified in `logs/<id>/observed_sources.tsv`.
- License: public domain, U.S. Government work. From <https://www.eia.gov/about/copyrights_reuse.php>: "U.S. government publications are in the public domain and are not subject to copyright protection. You may use and/or distribute any of our data, files, databases, reports, graphs, charts, and other information products that are on our website". EIA asks for an acknowledgment that includes the publication date.

## Shape and conversion

Each natural record is one BA × one published six-month file × one quantity: about 4,344 to 4,417 hourly values in UTC hour-ending order.

**Conversion.** Columns are selected by header name. The `(Imputed)` and `(Adjusted)` variants, the demand forecast and the fuel-mix columns are excluded. Thousands separators are stripped, then each cell goes through `int()` and `struct.pack('<i')`.

**Missing values.** Build and an independent verifier apply the same policy:
- Cells with |value| > 300,000 MW are missing. These are telemetry sentinels or wraps such as 2147480000 and 4294975xx.
- Leading and trailing missing hours are trimmed.
- A record is dropped if it has more than 5% interior missing hours, fewer than 1,000 values, one value above 50%, fewer than 32 distinct values, or an identical run longer than 168 h.
- Interior missing hours are omitted, not imputed. Each index row records `missing_hours`.

**Dropped records.** Drop counts are in `build_summary.json`:

| reason | demand | net generation |
|---|---|---|
| empty | 210 (generation-only BAs) | 1 |
| missing | 36 | 47 |
| short | 5 | 6 |
| constant_run | 3 | 9 |
| dominant_value | 0 | 40 |
| few_distinct | 0 | 2 |

**Width.** Six large BAs genuinely exceed int16: PJM, MISO, ERCO, SWPP, SOCO and CISO. int32 is the smallest standard width for the quantity's natural range.

## Accepted output

| series | samples | values | bytes | BAs |
|---|---|---|---|---|
| `eia930_ba_demand_mw_i32` | 1,154 | 5,033,774 | 20,135,096 | 56 |
| `eia930_ba_net_generation_mw_i32` | 1,303 | 5,671,937 | 22,687,748 | 67 |
| total | 2,457 | 10,705,711 | 42,822,844 | 69 |

- Sample size: minimum 1,416, median 4,367, maximum 4,417 values.
- Stored range: -230,126 to 262,651 MW.
- 661,001 values (6.17%) and 380 samples exceed int16.
- 742 samples omit interior missing hours, 22,192 hours in total.
- Aggregate SHA-256 of the sample payloads in index order: `85090d1398eee41a17f0b54818fc9b2a8a6f17dcf6e8f3687377666cb2420ff3`.
- zlsim verdict: OK.
  - Demand: nearest `wikimedia_pageviews_daily_u32` at 0.0426, loss 0.247.
  - Net generation: nearest `wikimedia_pageviews_daily_u32` at 0.0456, loss 0.206. Its tightest compressor match, binance trade_count, has loss 0.005 but distance 0.072.

**Documentation correction.** The manifest and README say 277 raw cells exceed the 300,000 MW bound. The judge's recount of the raw `Demand (MW)` and `Net Generation (MW)` columns finds 523:
- by sign: 279 positive and 244 negative, mostly in 2015 H2, 2016 H1 and 2019 H1
- by column: 269 in demand and 254 in net generation
- 266 of them fall inside kept samples, per the index `implausible_cells`

The bytes are unaffected, because the rule is applied identically in build and verify. The figure should be corrected the next time the recipe is touched.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it; it passed in 1:32.
  - It re-derived all 22 CSVs with a separate parser (DictReader, strptime, Decimal) and byte-compared all 2,457 samples.
  - It found no stray files and matched the manifest counts.
  - It confirmed all payloads are pairwise distinct by sha256.
- **Bytes:** I inspected samples with `struct` (scripts in `/tmp/autocollect/eia930_ba_hourly_balance_mw_i32/`).
  - The first PJM 2024 H1 values (85298, 85006, 83761) match the raw CSV rows at 06:00–08:00 UTC.
  - Curves show clear diurnal cycles (TAL, BPAT, CISO).
  - Consecutive half-years are contiguous: 2,229 of 2,295 joins have a 1-hour gap, and none overlap.
- **Mode share:** median 0.3%, maximum 48.8%. The maximum is hydro NG zeros (SEPA, YAD), which are genuine. The driver listed no fill warnings.
- **Near-duplicates:**
  - The best aligned cross-BA value coincidence is 2.7%.
  - D vs NG of the same BA-half peaks at 26.4% (TAL).
- **Width:** 660,465 of the 661,001 values outside int16 belong to the six large BAs, so the int32 width is not carried by spikes.
- **Network and credentials:** network calls appear only in `download.sh` (curl). Build and verify read local files only. No credentials anywhere in the recipe.
- **Rights:** I re-fetched the EIA copyright page and quoted it above.
- **Novelty:** `novelty.py` was run on the URL, distinctive terms, and grid-load terms (entsoe, opsd, ercot, caiso, pjm, system or hourly load), plus `--type/--instrument/--archive`.
  - There are no matches in recipes, registry, ledger or downstream, apart from this staging recipe and its ledger row and the ERCOT wind-forecast f64 family.
  - The eia.gov host is shared only with `eia_petroleum_barrel_prices`.
