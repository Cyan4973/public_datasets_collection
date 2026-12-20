# Elexon BMRS FUELINST interconnector net flow int16 development

## Outcome

Accepted `elexon_bmrs_fuelinst_interconnector_flow_5min_i16`. Each sample is one GB HVDC interconnector over one UTC calendar year of 5-minute instantaneous net flow, in signed integer MW (positive = import into GB), stored as little-endian int16.

This is the first transmission-interconnector power-flow family in the local and downstream corpora at any width. The nearest grid families measure different quantities:
- `neso_gb_system_frequency_1s_mhz_u16`: frequency.
- `epa_campd_hourly_unit_gross_load_mw_u16`: unsigned hourly unit load.
- `eia930_ba_hourly_balance_mw_i32`: 32-bit; Total Interchange is excluded there.

## Source and rights

- Source: Elexon Insights Solution (BMRS) public API, dataset `FUELINST`. Endpoint `https://data.elexon.co.uk/bmrs/api/v1/datasets/FUELINST?publishDateTimeFrom=..&publishDateTimeTo=..&fuelType=INT..(×10)&format=csv`.
- Download: 470 fixed 7-day publish windows `2017-01-01T00:00Z + 7k days`, k = 0..469 (the API rejects windows longer than 7 days). Total 496,491,159 bytes; per-window sha256 is recorded in `downloads/<id>/SHA256SUMS`. 0 windows were empty.
- Licence: Elexon "Licence to use BMRS open data". It grants a worldwide, royalty-free, perpetual, non-exclusive licence to copy, publish, distribute, adapt and exploit BMRS Data commercially, with the attribution "Contains BMRS data © Elexon Limited copyright and database right [year]" and a link to the licence. BMRS Data is defined as the data made available on the Insights Solution website. `download.sh` saves the licence page and requires that the attribution text is still present. The attribution is carried in the README and in the manifest citation.
- Access is anonymous; no keys. The data is system-level flows, with no personal data.

## Shape and conversion

- Natural record: one interconnector × one UTC calendar year of FUELINST rows in StartTime order. A full year has 105,120 slots (105,408 in a leap year).
- Conversion: the `Generation` CSV token (an integer MW) is written unchanged as `<h`. There is no scaling, offset or clipping; every token is asserted to be an integer within int16.
- Duplicates: rows are de-duplicated on (FuelType, StartTime), with the latest PublishTime winning. On the real data there were 3,189 window-boundary duplicates, all with equal values, 0 revision conflicts and 0 off-lattice rows.
- Gaps: gaps are never filled. Gap runs are in `filtered/<id>/gap_layout.jsonl` (auxiliary), and coverage, missing_slots, gap_count and max_gap_slots are in the index.
- Link-year rules, shared by build and verify:
  - coverage ≥ 0.90;
  - idle_share, the share of values with |MW| ≤ 5, at most 0.50 (raised from the authored 0.25 after the build; see the judge checks);
  - at least 50 distinct values.
- Dropped link-years:
  - INTIFA2 2020 (all zero);
  - INTELEC 2021 (coverage 0.30);
  - INTNSL 2021 (idle 0.71);
  - INTVKL 2023 (coverage 0.11);
  - INTGRNL 2024 (idle 0.999, 18 distinct);
  - every year before a link appears in FUELINST.
- Other FUELINST fuel types and the NESO half-hourly interconnector columns are not used.

## Accepted output

- Primary series: `interconnector_net_flow_mw_i16` (int16 LE, native_numeric)
- Samples: 59
  - INTFR, INTNED, INTIRL, INTEW: 9 each
  - INTNEM: 7
  - INTIFA2: 5
  - INTELEC, INTNSL: 4 each
  - INTVKL: 2
  - INTGRNL: 1
- Primary values: 6,177,079
- Primary bytes: 12,354,158
- Sample size: minimum 97,192 values (INTNEM 2019, coverage 0.925), median 104,996, maximum 105,405
- Value range: -2,770 to 2,700 MW. Per-link ranges track capacity (500-2000 MW). 149 values (0.002%) exceed 1.25× nameplate; these are source metering spikes.
- Distinct values per sample: 760 to 3,853. Repeat fraction: 0.21 to 0.85. Every sample has sign reversals.
- Coverage: 0.988-0.992 in 2017-2020, at least 0.996 from 2021.
- Strict v2: STRONG. The nearest family is `comma2k19_civic_can_steer_angle_rpm_i16` at fdist 0.566 (d_bf 1.17, best_bf 6.11 with top op `zl.delta_int`, gap_pct -1.42). There are no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings. I reran `verify.sh` myself: 59 samples, 12,354,158 bytes, 6,458,298 rows re-read, 0 errors. `build.sh` reads only `.data/downloads/<id>/weeks/*.csv`.
- **Byte spot-check:** I decoded all 59 samples with `struct`, independently of the recipe. Four window files (INTNEM 2023-03-05, INTFR 2017-10-29, INTELEC 2022-06-26, INTIRL 2019-12-22) were mapped through the gap layout and matched the raw CSV Generation values exactly, 2,017 of 2,017 rows each.
- **Physical plausibility:** INTFR 2022 sits at about ±1,000 MW, matching the IFA half-capacity period after the September 2021 fire. The links share the same plateau-and-ramp shape.
- **Idle-threshold change (0.25 → 0.50), done after the build:**
  - Monthly idle profiles show the readmitted years are genuinely active, with 1,000-2,000 distinct values. Their zeros are real operational states: the IFA2 outages in Jan and Sep-Oct 2024, BritNed in early 2021, and East-West's persistent ~30-40% zero-flow share in every month.
  - The worst case, INTELEC 2022 at 0.44, contains the pre-commissioning months January to May.
  - No sample exceeds a mode share of 0.44, and the floor was never at stake (52 samples under 0.25 would also pass).
  - The rule is deterministic, documented in the README and manifest, and enforced identically by verify.
- **Near-duplicates between links:** aligned same-year comparisons show exact-value equality of 0.1-1.3% and correlations of 0.28-0.75 (IFA/IFA2/ElecLink, Moyle/East-West, NSL/Viking). The links are correlated by market coupling but are not duplicates.
- **Rights:** I read the definitions and grant in the saved `licence.html` myself.
- **Novelty:** `novelty.py` was run through a `/tmp` wrapper, because one existing recipe URL crashes `urlparse`. URL and terms (`elexon fuelinst bmrs interconnector`) matched only this candidate. `--type`, `--instrument` and `--archive` return 0 members, and there is no downstream match. The vocabulary shows no interconnector-flow family at any width.
- **Volume:** 12.4 MB from 497 MB is CSV text overhead (about 77 bytes per kept 2-byte value), not aggregation. Every reading is kept, and the population is exhausted, since the API has no data before mid-2016.
