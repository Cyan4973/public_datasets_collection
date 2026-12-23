# ODRE / RTE éCO2mix regional half-hourly exchanges and nuclear generation (int16 MW)

Source: RTE éCO2mix regional balance, ODRÉ dataset
[`eco2mix-regional-cons-def`](https://odre.opendatasoft.com/explore/dataset/eco2mix-regional-cons-def/)
("Données éCO2mix régionales consolidées et définitives"), publisher RTE,
**Licence Ouverte v2.0 (Etalab)** (stated in the dataset metadata; checked by
`download.sh`).

## What is collected

Two primary int16 series, exact integer MW as published, one sample per
administrative region x local (Europe/Paris) calendar year, 2013-2025, all
rows `nature = "Données définitives"`:

| series | source field | regions | samples | values |
|---|---|---|---|---|
| `ech_physiques_mw_i16` | `ech_physiques` (net physical exchange, signed) | all 12 mainland regions | 156 | 2,734,524 |
| `nucleaire_mw_i16` | `nucleaire` (regional nuclear generation) | 7 nuclear-hosting regions (24, 28, 32, 44, 75, 76, 84) | 91 | 1,595,139 |

Total 247 samples, 4,329,663 values, 8,659,326 bytes. Each sample holds
17,518 values (17,566 in 2016/2020/2024, 17,517 in 2013).

The two series are different physical quantities of the same table (a signed
boundary-flow balance vs. a non-negative generation aggregate with outage steps
and plateaus); they are kept as separate homogeneous series. Nuclear is not
emitted for the five regions without plants (11, 27, 52, 53, 93), whose
`nucleaire` is null (2013-2019) or 0 (2020-2025); build and verify assert this.
Other columns (consommation, other sectors, the text-typed `eolien`, TCO/TCH
ratios) are intentionally excluded. The partial 2026 year
(`Données consolidées`) is not requested.

## Time axis and DST

The source publishes exactly 48 local-clock slots per local day (2,880,672 =
12 regions x 4,991 days x 48 at probe time), and `date_heure` is a derived UTC
stamp:

- Last Sunday of March: the non-existent local slots 02:00 and 02:30 are
  filler rows whose `date_heure` duplicates the real 03:00/03:30 instants and
  whose values copy a neighbouring slot (02:00 = 03:00 every year; 02:30 =
  01:30 up to 2019 and = 03:30 from 2020). They are dropped (2 per sample).
- Last Sunday of October: only one occurrence of local 02:00-02:59 is
  published (as CET); the CEST occurrence (00:00Z-00:59Z) is missing. This
  single 1-hour gap is asserted and not filled.

Year boundary = the local `date` field, i.e. UTC
`[Y-1-12-31T23:00Z, Y-12-31T23:00Z)`. This is also the exact
définitives/consolidées boundary (the consolidated rows start at
2025-12-31T23:00Z). A UTC-year cut would include one consolidated hour in 2025
and still contain the spring duplicates.

## Missing values

Only the very first half-hour of the dataset (2013-01-01 00:00 local) is null
in every region; it is dropped and counted (`null_cells_dropped` in the index).
A region-year null share above 0.1% would be fatal. All cells are integers
(ODS type `int`); max |value| 13,959, well inside int16.

## Scripts

- `download.sh`: metadata check (license, publisher, record count, field
  types), then 156 `exports/csv` requests with server-side `select`/`where`
  (`code_insee_region` and the local-year UTC bounds), ~1.3 MB each
  (~205 MB total), each validated for BOM, header, 48 unique slots per local
  day, `nature`, and integer-or-empty cells. Validated files are reused.
- `build.sh`: synthetic DST self-test, then positional derivation
  (`scripts/eco2mix.py build`), writes samples, `index/<id>/samples.jsonl`
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent derivation that converts every local
  (`date`, `heure`) to UTC with the EU DST rule, requires it to reproduce
  each published `date_heure`, drops non-existent local times, and compares
  payload bytes, index rows, manifest totals, median, int16 range, null share
  and non-constancy.

## Notes and caveats

- Values in small regions (e.g. Bretagne exchanges 0..4,600 MW) and large ones
  (Auvergne-Rhône-Alpes -12,800..3,600 MW) differ in magnitude but share the
  unit, 1 MW lattice, cadence and metering process.
- Occitanie nuclear (Golfech, 2 units) has long full-outage stretches: zeros
  cover ~51% of 2023; small negative values (auxiliary consumption) appear
  before 2020 where later years publish 0.
- Region x calendar year is the conventional boundary of a continuous
  regional record; whole-region concatenation (227,877 values) would be the
  alternative if requested.
