# Elexon BMRS Physical Notifications: GB CCGT BM Units, breakpoint levels, int16

Balancing Mechanism **Physical Notifications** (Elexon BMRS dataset `PN`) of
the GB combined-cycle gas turbine (CCGT) BM Units. A PN is the generator's
own declared expected output schedule, submitted to the Balancing Mechanism as
contiguous piecewise-linear segments `(timeFrom, timeTo, levelFrom, levelTo)`
in integer MW, with minute-resolution ramp breakpoints inside settlement
periods and long exact plateaus.

One sample = one BM Unit x one UTC calendar year (2017-2025): the `levelFrom`
of every segment whose `timeFrom` lies in the year, in `(timeFrom, timeTo)`
order, followed by the final segment's `levelTo`, written as raw
little-endian `int16`. Nothing is resampled to a time grid.

Contains BMRS data © Elexon Limited copyright and database right 2017-2025.
Licence: <https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/>

## Source and licence

- API: `https://data.elexon.co.uk/bmrs/api/v1/datasets/PN/stream?from=Y-01-01T00:00Z&to=Y+1-01-01T00:00Z&bmUnit=<unit>`
  (anonymous HTTPS, JSON only, gzip on request). The window is
  overlap-inclusive and records come in no particular order.
- Units: `sources.tsv` pins all 61 BM Units with `fuelType == "CCGT"` and an
  Elexon BM Unit id in `/reference/bmunits/all` as fetched 2026-12-20
  (2,204,962 B, sha256 `8dab84c9...6260efb`): 53 `T_` (transmission) and 8
  `E_` (embedded) units. `download.sh` re-fetches the list and reports drift,
  but always uses the pinned list.
- Licence: Elexon licence to use BMRS data (worldwide, royalty-free,
  perpetual, commercial use and redistribution allowed with the attribution
  statement above). The same basis as the accepted
  `elexon_bmrs_fuelinst_interconnector_flow_5min_i16`. `download.sh` checks
  that the live licence page still carries the attribution text.

## Scripts

- `download.sh`: licence page, BM Unit reference list, then 549 per-unit
  per-year PN stream requests (61 units x 9 years), stored gzip as
  `downloads/<id>/pn/<unit>/<year>.json.gz`. Each body is validated by
  `scripts/pn.py validate` (JSON list, PN keys, dataset `PN`, requested
  `bmUnit`, timestamps inside the window, numeric levels) before it is
  renamed. Empty years are valid (unit not registered). It pauses 0.5 s
  between calls, retries with stall-based limits (no `--max-time`), and
  skips files that already validate. It never issues an all-BMU query.
  Expected ~200-300 MB.
- `build.sh`: `scripts/pn.py build`. Per unit-year: keep segments with
  `timeFrom` in the year, drop exact duplicate records, sort, apply the rules
  below, and write `samples/<id>/pn_level_mw_i16/<UNIT>_<YEAR>.bin`, plus
  `index/<id>/samples.jsonl`, `filtered/<id>/build_summary.json` (every
  unit-year with its statistics and exclusion reasons) and
  `filtered/<id>/gap_layout.jsonl` (gap runs of the kept samples).
- `verify.sh`: `scripts/pn.py verify` re-derives every unit-year on its own
  path (gzip.open/json.load, datetime.fromisoformat, struct `<h`),
  byte-compares the samples, re-checks the index statistics and the manifest
  scope, and rejects degenerate and byte-identical samples.

## Unit-year rules (build and verify)

| rule | threshold | why |
|---|---|---|
| time coverage (union of segments / year) | >= 0.90 | partial years (commissioning, closure, API gaps) |
| active share (levels with \|MW\| > 5) | >= 0.50 | mothballed / long-outage years would be zero-filled samples |
| distinct levels | >= 20 | degeneracy |
| mode share (most frequent level) | <= 0.80 | plateau-degenerate baseload years (gate fill warning) |
| overlapping segments | <= 10 | resubmission conflicts |
| integral levels within int16 | all | width honesty |

The card's ">= 20k segments" idea was dropped. A flat half-hourly schedule
has 17,520 segments per year, and probe baseload units have 17.5-19.3k, so
that rule would have kept only ramp-heavy units. Time coverage is the actual
completeness criterion.

## Data notes (from probes, 2026-12-20)

- Levels are JSON integers. Probe ranges: T_HUMR-1 2023 40..1251 MW (1,104
  distinct), T_PEMB-11 0..453, T_GRAI-6 0..430, E_FAWN-1 0..145. In a
  scouting week across all BMUs the range was -812..1400, so int16 holds the
  values natively.
- Segments join (`levelTo == next levelFrom`) except at settlement-period
  steps. For example, T_PEMB-11 2023 has 3,325 such steps, nearly all after
  flat segments, so no level is lost. When the segment before a step is
  sloped, its end level is not in the sample. These are counted per sample
  (`dropped_sloped_end_levels`, 9 of 101,876 values across the four probe
  samples).
- Every probed unit shows the same two system-wide gaps in 2023
  (2023-07-17 22:30-23:00 and 2023-12-29 05:00-05:30). Gaps are recorded,
  never filled.
- No exact duplicates or overlaps were found in the probes. Both are handled
  and counted anyway.
- Probe Strict v2 gate (4 samples of 2023): STRONG, nearest family
  `wa_fuelwatch_station_daily_ulp_price_u16` at fdist 0.52. The anticipated
  neighbour `epa_campd_hourly_unit_gross_load_mw_u16` (hourly metered unit
  load) is not among the nearest families. Keeping the raw breakpoint
  sequence, rather than resampling to a grid, is what separates this family
  from CAMPD.

## Realized scope (build 2026-12-20)

- Download: 549 files, 183,403,983 B gzip (plus 2.2 MB reference list and
  licence page), 735 s.
- Output: 269 samples from 50 BM Units (21 of the samples are from `E_`
  units), 5,964,478 int16 values, 11,928,956 B. Values per sample: 16,606 to
  54,605 (median 19,435). Kept levels range from 0 to 1,265 MW; no kept
  sample contains a negative level.
- Samples per year: 2017 44, 2018 39, 2019 37, 2020 20, 2021 35, 2022 36,
  2023 27, 2024 15, 2025 16. The decline tracks GB CCGT fleet utilisation:
  later years fail `active_share`.
- Exclusion reasons (one unit-year can have several): active_share<0.5 265,
  mode_share>0.8 125, distinct<20 61, coverage<0.9 4, no_segments 9.
- Totals over kept samples: 5,681 gaps, 0 overlaps, 0 duplicate records,
  339,193 level discontinuities, 8,657 dropped sloped end levels (0.15% of
  values).
- Strict v2 (`zlsim.py gate`): STRONG, not redundant, no fill, interleave or
  sibling warnings. The nearest family is `nyc_311_descriptor_u16` at fdist
  0.54. `epa_campd_hourly_unit_gross_load_mw_u16` is at fdist 0.57 with
  d_bf 3.76, so it is not a clone. Own ratio is about 277x: PN levels repeat
  over long plateaus.

## Homogeneity

The family covers one fuel class (CCGT gas units, including CHP-type `E_`
embedded CCGTs), one quantity (declared PN level), one unit (integer MW) and
one generation process (BM PN submissions). Wind, batteries, pumped storage,
nuclear and interconnector BM Units are not requested.
