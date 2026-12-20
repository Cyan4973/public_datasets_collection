# Energinet EDS PrivateConsumptionHeatingHour — hourly household consumption, integer Wh (uint32)

Energinet's Energi Data Service (EDS) publishes the dataset
[`PrivateConsumptionHeatingHour`](https://www.energidataservice.dk/tso-electricity/PrivateConsumptionHeatingHour)
(datasetId 131, "Private Consumption per Housing and Heating Categories by
Municipality and Hour"). It holds the hourly electricity consumption of Danish
private households, metered by DataHub smart meters and summed per cell. A cell
is a combination of:

- one of the 98 municipalities (`MunicipalityCode` 101..860),
- one BBR housing category (`Etageejendom`, `Parcel- og rækkehuse`,
  `Fritidshuse`, `Andet`, `Ukendt`),
- one BBR heating category (`Elvarme eller varmepumpe`, `Andet`).

Each hour has about 635 to 653 cells. The publisher's anonymisation rule (at
least 20 meters per cell, 60 % dominance) merges small cells, for example
HeatingCategory `-`. Merged cells measure the same quantity over a coarser cell.

## What is collected

- **Scope:** the 48 UTC calendar months from 2021-01 (the first month of the
  dataset) to 2024-12. The dataset moved to DataHub 3.0 on 2025-10-07, and data
  can be revised up to 6 months back. Every collected month has therefore been
  final for more than 18 months.
- **Sample:** one per UTC month, 429,744 to 488,058 values (1.7–2.0 MB).
  Realized total: 48 samples, 22,624,194 values, 90,496,776 bytes.
- **Series** `eds_private_household_consumption_wh_u32`: `ConsumptionkWh` as
  exact integer watt-hours, little-endian uint32. Values run over all cells of
  hour 0, then all cells of hour 1, and so on, in the order the API publishes
  them. This order is requested explicitly as `sort=TimeUTC asc,
  MunicipalityCode asc, HousingCategory asc, HeatingCategory asc`, and the
  recipe never re-sorts. The repeating cross-section of about 640 cells, plus
  the diurnal and seasonal cycles, is what makes this material distinctive.
- **Value range** (probe of 2021-01): 2,100 Wh to 108,331,159 Wh (Copenhagen
  apartments at the evening peak). About 87 % of the values exceed 65,535 Wh,
  so the upper bytes are genuinely used.

## Conversion

The API returns a CSV that starts with a UTF-8 BOM, separates fields with `;`
and uses a decimal comma, for example `2021-01-01 00:00:00;101;Andet;Andet;2092,348000`.
The source always prints six decimals, and digits after the third are always
zero. The recipe checks this on every value: the 0.001 kWh (1 Wh) lattice is
native. The conversion is `Wh = int(whole)*1000 + int(first three decimals)`.
Exact published zeros are kept as 0 Wh. They are rare: 2021-05 has one, at
`2021-05-30 11:00:00;825;Ukendt;Elvarme eller varmepumpe;0,000000`. Negative,
malformed or out-of-range values reject the month.

## Request

```
https://api.energidataservice.dk/dataset/PrivateConsumptionHeatingHour/download
  ?format=csv&start=YYYY-MM-01T00:00&end=<next>-01T00:00&timezone=UTC
  &columns=TimeUTC,MunicipalityCode,HousingCategory,HeatingCategory,ConsumptionkWh
  &sort=TimeUTC%20asc,MunicipalityCode%20asc,HousingCategory%20asc,HeatingCategory%20asc
```

- `timezone=UTC` is required. Without it, `start` and `end` are read as Danish
  local time, and the window shifts by one hour.
- The API ignores `Range` and does not gzip. Each month (about 30 MB, about 8 s)
  is fetched whole into a fresh `.part` file. curl fails if the body is shorter
  than Content-Length.
- The key columns cost about half of the download (about 63 B per row instead of
  about 31 B with `TimeUTC` alone). They are kept so that every month can be
  checked for ordering, duplicate keys and per-hour completeness.
- Expected download: about 1.45 GB in total.

## Validation (download, build and verify)

The download and build steps share one validator, `scripts/eds_month.py`. It
rejects a month on any of:

- a missing BOM or a wrong header;
- a row without exactly 5 fields;
- a time outside the month;
- a bad municipality code;
- (TimeUTC, MunicipalityCode) going backwards, or a repeated 4-column key;
- a missing UTC hour;
- a last hour of the month with fewer than max(500, 0.95 × median) rows
  (truncation guard: a cut-off time-sorted export ends in a partial hour or
  is missing hours);
- any hour with fewer than 250 rows, or more than 25 % of the month's hours
  below the max(500, 0.95 × median) floor;
- a value that is malformed, off the lattice, negative, or ≥ 2^32.

Hours below the floor but within those limits are kept as published. The
source itself has them. For example, 2021-09-07 22:00 to 2021-09-08 21:00 UTC
(one Danish local day) is published with 306 coarser cells per hour instead
of about 635, and the same 306 rows came back on three separate fetches.
Their count is recorded per sample as `reduced_cell_hours` in the index.

No rows are ever dropped or imputed.

`months.tsv` holds a sha256 pin for each of the 48 months. The pin for
2021-01 was recorded during probing on 2026-12-20; the other 47 were copied
from `logs/<id>/observed_sources.tsv` after the driver download of the same
day (48 CSVs, 1,418,533,752 bytes). Once a month has a
pin, any byte change makes the download and verify steps fail. This happens if
the publisher revises or re-serialises that month.

`verify.sh` re-derives every sample with an independent parser (`csv` module
and `decimal.Decimal`) and compares the bytes. It also checks:

- the source hashes against the pins, and the index fields and min/max;
- the manifest totals;
- at least 1000 distinct values per sample;
- at least 10 % of values above 65,535 Wh;
- that no two samples are byte-identical.

## License

CC BY 4.0, per the Energi Data Service
[terms and conditions](https://www.energidataservice.dk/terms-and-conditions):
"Data published on Energi Data Service is subject to the conditions of
Creative Commons CC-BY 4.0. Users may copy, change and distribute data freely,
even for commercial purposes." The exceptions listed there are price datasets
only. Attribution: Energinet / Energi Data Service.

## Caveats

- **Varying cells per hour:** the number of cells per hour changes slightly over
  time as the anonymisation merges move. A month's sample length is therefore
  not exactly hours × constant.
- **Revised publications:** the data was re-published through DataHub 3.0. The
  values are those served in December 2026, which may differ from the values
  originally served in 2021–2024.
- **Nearest corpus families:** `eia930_ba_hourly_balance_mw_i32` (per-BA hourly
  MW time series) and other energy-load families (UCI electricity load
  diagrams, LCL, IDEAL, UK-DALE). This recipe differs from them in two ways:
  - samples are time-major cross-sections of about 640 heterogeneous cells
    rather than one entity's time series;
  - values sit on an exact 1 Wh integer lattice spanning 3 to 8 decimal digits.
