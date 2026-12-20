# Elexon BMRS FUELINST — GB interconnector net flow, 5-minute, int16

Contains BMRS data © Elexon Limited copyright and database right 2017-2025.
Licence: <https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/>

## What is collected

The Elexon BMRS dataset **FUELINST** (generation outturn by fuel type,
instantaneous, every 5 minutes) reports one row per fuel type per 5-minute
`StartTime`. Ten of its fuel types are the GB electricity interconnectors.
For these, `Generation` is the net MW flow across the HVDC link, positive for
import into GB and negative for export:

| FuelType | Link | Capacity | In service |
|---|---|---|---|
| INTFR | IFA (GB–France) | 2000 MW | pre-2017 |
| INTIFA2 | IFA2 (GB–France) | 1000 MW | 2021 |
| INTELEC | ElecLink (GB–France) | 1000 MW | May 2022 |
| INTNED | BritNed (GB–Netherlands) | 1000 MW | pre-2017 |
| INTNEM | Nemo Link (GB–Belgium) | 1000 MW | 2019 |
| INTNSL | North Sea Link (GB–Norway) | 1400 MW | Oct 2021 |
| INTVKL | Viking Link (GB–Denmark) | 1400 MW | end 2023 |
| INTIRL | Moyle (GB–N. Ireland) | 500 MW | pre-2017 |
| INTEW | East-West (GB–Ireland) | 500 MW | pre-2017 |
| INTGRNL | Greenlink (GB–Ireland) | 500 MW | 2025 |

One sample = one link x one UTC calendar year (2017-2025) of 5-minute
readings in `StartTime` order, stored as raw little-endian **int16** MW (the
native integer token, unchanged). A full year holds 105,120 slots (105,408
in a leap year).

Single primary series `interconnector_net_flow_mw_i16`. All samples share the
unit, the 1 MW lattice, the 5-minute FUELINST process and the sign
convention; links differ only in capacity. Other FUELINST fuel types (CCGT,
WIND, NUCLEAR, ...) are a different regime and are not requested. The NESO
historic-demand interconnector columns (half-hourly) are deliberately not
built.

## Source and download

- API: `https://data.elexon.co.uk/bmrs/api/v1/datasets/FUELINST` with
  `publishDateTimeFrom` / `publishDateTimeTo` (both inclusive, at most 7 days
  apart), ten repeated `fuelType` parameters, `format=csv`.
- `download.sh` fetches 470 fixed windows `2017-01-01T00:00Z + 7k days`
  (`python3 scripts/fuelinst.py windows`), about 0.4–1.6 MB each, roughly
  500 MB in total, sequentially with a 0.3 s pause and curl retries. Each
  body is validated before it is kept: exact header
  `Dataset,PublishTime,StartTime,SettlementDate,SettlementPeriod,FuelType,Generation`,
  7 fields, `Dataset = FUELINST`, interconnector FuelType, integer
  `Generation` within int16, `PublishTime` inside the requested window, and
  not a JSON/HTML error body. Header-only windows (API outages) are accepted
  and counted, but more than 5 is fatal. The licence page is fetched too, and
  it must still contain the attribution statement.
- Probes (2026-12-19): the API has no FUELINST data before mid-2016. A
  multi-fuel 7-day CSV is 0.62 MB (2017, 4 links) to 1.4 MB (2024, 9 links).
  `PublishTime = StartTime + 5 min` in every row checked. FUELINST has a gap
  of about 2 days at 2017-06-01..06-02.

## Link-year rules (build and verify apply them identically)

1. **Coverage**: at least 90% of the calendar slots must be present.
2. **Activity**: `idle_share`, the share of values with |MW| ≤ 5, must be at
   most 0.50. FUELINST reports a link as `0` (or ±1..5) before commissioning
   and during long outages. This rule removes pre-commissioning and
   mostly-dead years without a hand-made date table. The first draft used
   0.25, but on the real data that also dropped clearly active years with
   1,000–2,000 distinct values: INTEW 2021/2022/2025, INTIFA2 2024, INTELEC
   2022/2024 and INTNED 2021, with idle shares from 0.27 to 0.44. The
   screener only asked to exclude *near-constant* outage years, so the cap
   was raised to 0.50. Kept years can therefore hold real outage zero runs;
   the highest is INTELEC 2022 at 0.44, which includes the months before
   commissioning in May 2022.
3. **Degeneracy**: at least 50 distinct values.

Every link-year, whether kept or dropped, is listed with coverage,
idle_share, distinct count, range and exclusion reasons in
`filtered/<id>/build_summary.json`.

## Missing values, duplicates and revisions

- Gaps are left as gaps, never imputed. The gap runs (`[start_slot,
  length]`, 5-minute slots from Jan 1 00:00Z) of every kept sample are in
  `filtered/<id>/gap_layout.jsonl`. `coverage`, `missing_slots`, `gap_count`
  and `max_gap_slots` are in the index.
- The row published exactly on a window boundary appears in two windows.
  Equal duplicates on (FuelType, StartTime) collapse. If values differ, the
  latest `PublishTime` wins and the conflict is counted. Different values at
  an identical PublishTime are fatal.
- A StartTime off the 5-minute lattice is dropped and counted; more than 0.1%
  of such rows is fatal.

## Verification

`verify.sh` re-reads all windows through `csv.DictReader` and
`datetime.fromisoformat`, re-applies the rules, and rebuilds every sample
with `struct.pack('<h')` for a byte comparison. It then:

- re-checks the index statistics: sha256, stored-dtype min/max, distinct
  count, coverage, idle_share and gaps;
- requires exactly the rule-passing link-years to be indexed;
- rejects degenerate and byte-identical samples;
- checks the manifest `sample_count` and `total_size_bytes`.

The parser and the rules were self-tested on a synthetic 470-window tree with
gaps, an idle link, boundary duplicates and a revision conflict. A one-byte
tampering of a sample was detected.

## Realized scope (build of 2026-12-19)

The API returned 6,458,298 rows across 470 windows. None of the windows was
empty and no rows were off the 5-minute lattice. There were 3,189
window-boundary duplicates, all equal, and 0 revision conflicts. **59
samples** were kept, holding 6,177,079 int16 values (12,354,158 bytes, about
209 KB per sample):

| Link | Kept years | Dropped (reason) |
|---|---|---|
| INTFR | 2017–2025 (9) | – |
| INTIFA2 | 2021–2025 (5) | 2020 (all 0, coverage 0.82) |
| INTELEC | 2022–2025 (4) | 2021 (coverage 0.30, idle) |
| INTNED | 2017–2025 (9) | – |
| INTNEM | 2019–2025 (7) | – |
| INTNSL | 2022–2025 (4) | 2021 (idle 0.71) |
| INTVKL | 2024–2025 (2) | 2023 (coverage 0.11, idle) |
| INTIRL | 2017–2025 (9) | – |
| INTEW | 2017–2025 (9) | – |
| INTGRNL | 2025 (1) | 2024 (coverage 0.40, idle 0.999, 18 distinct) |

Years before a link appears in FUELINST have no rows at all and are recorded
with coverage 0. Coverage in 2017–2020 is about 0.988–0.992, because of the
early FUELINST gaps (for example 2017-06-01..02). From 2021 on it is at least
0.996.

## Novelty

`elexon`, `fuelinst` and `bmrs` have no recipe, registry or ledger entries.
The nearest local grid families measure different quantities:
`neso_gb_system_frequency_1s_mhz_u16` (frequency),
`epa_campd_hourly_unit_gross_load_mw_u16` (unsigned hourly unit MW), and
`eia930_ba_hourly_balance_mw_i32` (32-bit). This one is new as a source and a
quantity: a signed, plateau-heavy 5-minute transmission-interconnector flow.
