# NZ EMI half-hourly unit-level generation energy (kWh), uint32

This recipe collects whole-number **energy injected into the grid (kWh)** by
each large New Zealand generating unit in each 30-minute trading period. The
values come from reconciliation revenue meters at unit level. The fleet
covers hydro, thermal and geothermal units such as Huntly UN1-UN6, Manapouri
G1-G7, Benmore, Clyde, Ohau A/B/C, Tokaanu, Stratford, Otahuhu B, New Plymouth and Whirinaki. The source
is the Electricity Authority's EMI wholesale dataset
`Metered_data/Unit_level_generation_IR`
(<https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Unit_level_generation_IR>).
It is served from the anonymous Azure container
`emidatasets.blob.core.windows.net/publicdata`.

One sample is one monthly CSV (`YYYYMM_Unit_level_generation.csv`). The
recipe takes every month of the per-unit era except two: **319 samples,
2000-01 to 2026-09 minus 2016-09 and 2017-11** (see "Excluded months"),
from 171,464,848 downloaded bytes. The realized output is 26,516,980 uint32
values (106,067,920 bytes). Months hold 55,632 to 117,662 values each, from
40 to 79 units: about 79 units in 2000, 43 in 2007-06..2008-03 (Genesis
rows are dropped, see Gen_Type), and 54-55 in most later months. The median is
80,352 values.

## License and attribution

CC BY 4.0. The Electricity Authority copyright statement,
<https://www.ea.govt.nz/copyright-disclaimer-transparency/>, says:

> Copyright material on this website is protected by copyright owned by the
> Electricity Authority on behalf of the Crown. Unless indicated otherwise for
> specific items or collections of content (either below or within specific
> items or collections), this copyright material is licensed for re-use under
> the Creative Commons Attribution (CC-BY) 4.0 international licence.

The EMI site footer links to that statement. Its exclusions cover logos,
design, imagery, third-party works and MOSP agreements, not market data.

Caveat: no dataset-specific licence page exists. The grant is the Authority's
site-wide statement, the same evidence used by the accepted
`nz_emi_metered_reactive_power_net_kvarh_i32`.

Credit: *Electricity Authority (Te Mana Hiko), Electricity Market Information
(EMI), Metered_data/Unit_level_generation_IR, CC BY 4.0.*

## Distinctness from the other EMI recipes

This is the fourth recipe from the EMI archive. Each one collects a different
quantity, with a different generation process:

| recipe | quantity | where | sign / scale |
|---|---|---|---|
| `nz_emi_metered_reactive_power_net_kvarh_i32` | net **reactive** energy, kVArh | grid points of connection (GXP/GIP); all networks and traders | signed, mostly small, both signs |
| `nz_emi_energy_offer_tranche_megawatts_kw_u32` | **offered** capacity per price tranche, kW (bids, not metered output) | generator offer stack, 5 tranches per period | unsigned, stepwise offer levels |
| `nz_emi_final_energy_nodal_price_cents_i32` | nodal **price** | pricing nodes | signed price ticks |
| **this recipe** | **metered active energy injected per generating unit**, kWh | individual units behind grid injection points | unsigned, 0 to ~205,000, with capacity plateaus, ramps and long zero runs (33-48% zeros) |

The queued `nz_emi_grid_export_offtake_kwh_u32` candidate (Grid_export,
offtake at GXPs) is also a different quantity. The scout's local
feature-space pre-screen put it at fdist 0.615 from this recipe; the nearest
32-bit family was at fdist 0.311. The nearest local generation family,
`ons_brazil_geracao_usina_hourly_generation_kw_i32`, is hourly plant-level
generation for a different grid, sign convention and width class.

## Source layout

The header is
`POC,Unit_Code,Participant_Code,Gen_Measure,Flow_Direction,Gen_Type,Trading_date,TP1..TP50`.
Each row is one POC × unit × participant × trading date. Two layouts exist:

| months | date column | Trading date | TP cells |
|---|---|---|---|
| ..201912 | `Trading_date` | `DD/MM/YYYY` | plain integers (`24840`) |
| 202001.. | `Trading_Date` | `YYYY-MM-DD` | `NNN.0000` |

Headers are matched case-insensitively against the exact 57-column list.

### Why the recipe ends at 202609 (319 of the 323 listed files)

The container lists 323 files, 200001..202611. The last two files,
**202610 and 202611**, use a re-coded fleet and a different row order. The
202608 → 202610 comparison shows:

- Gone: the per-unit rows of Aviemore G1-G4, Ohau B G8-G11, Ohau C G12-G15,
  Huntly UN6 and Stratford G1.
- New: whole-station `STN` codes (ARA2201, JRD1101, LTN2201, MKE1101,
  NAP2202) and wind or geothermal station codes (TWC2201 TWF0, WWD1102/1103
  WWD0, KAW2201 KAW0, WKM2201 MOK0, WDV1101 TAP0, WHU1101 TAH0, MPE1101 KWK0,
  ISL0661 KPS0, WVY1101 U1).

That is a change in what a "unit" means (station aggregates and intermittent
wind farms instead of individual machines), so those two months are left out
to keep one population definition. `build` and `verify` fail on any `STN`
unit code. Every earlier probed month (200001, 200003, 200010, 200703,
200709, 201304, 201909, 202004, 202301, 202608) has no `STN` rows and uses
the same row order: POC block, then trading date, then unit.

### Excluded months: 201609 and 201711 (non-integral kWh)

The full download showed that in **201609** and **201711** the Genesis units
(HLY2201 UN1/UN2/UN5/UN6, RPO2201 G5/G6, TKB2201 G2/G3, TKU2201 G1-G4) are
published with two-decimal kWh written as 4-decimal cells (`191347.9300`,
`196343.0700`). That is 9,996 of 76,214 cells in 201609 and 10,285 of
76,320 cells in 201711. Every other month holds whole-number kWh only.
uint32 cannot store these values losslessly, rounding would fabricate values,
and dropping only the Genesis rows would leave a partial month. So both
files are excluded as whole records. They are left out of `sources.tsv` and
not downloaded, and `EXCLUDED_MONTHS` in both parsers makes build and verify
expect exactly 200001..202609 minus these two months. Any other non-zero
fraction is still fatal.

## Conversion

- Rows are taken in published file order, and TP1..TPn within each row. Each
  value is written as little-endian uint32. Date, POC, unit and participant
  codes are not emitted, not even as auxiliary series.
- `Gen_Measure` must be `kWh` on every row. Anything else is fatal.
- **Flow_Direction.** Only `I` (injection) rows are emitted. `X` (extraction,
  i.e. station load drawn from the grid) rows are dropped and counted per
  sample (`dropped_flow_x_rows`). Any other value is fatal. The first download
  found them in 200004, where Stratford `SFD2201` G1 (TANZ) has 30 `X` rows
  (the full build drops 214 such rows, in 200004, 200005, 200007, 200101,
  200103, 200104 and 200108).
  They are all zeros, and they sit in the alternate trading periods where
  that day's `I` row is blank. The `I` row's blank cells are skipped as
  interior blanks: 672 cells, 0.59 % of that month. `X` rows are skipped
  before the duplicate-key check, so the `I` row with the same
  POC/unit/participant/date is not a duplicate. Over the whole build there
  are 4,320 interior blank cells, all in six of those SFD months (at most
  0.63 % of a month). The final counts are in `build_stats.json`.
- **Gen_Type.** Only `F` rows are emitted. `I` rows are dropped and counted
  per sample (`dropped_non_f_rows`). The full build drops 3,662 such rows:
  2 in 200609, and every GENE row (HLY2201, TKU2201, RPO2201; 348-372 rows a
  month) in the ten months 200706..200803. `I` reads as an interim
  reconciliation status. Those ten months therefore cover 43 units instead of
  about 55. Any other Gen_Type value is fatal.
- TP cells must be whole, non-negative numbers. A non-zero fractional part,
  a minus sign or a value above uint32 is fatal. Duplicate
  POC/unit/participant/date keys and dates outside the file's month are fatal.
- **DST handling.** The number of trading periods per day is 46 on a DST-start
  day (23 h), 50 on a DST-end day (25 h), and 48 otherwise. The NZ rules
  changed during the span:

  | years | DST starts | DST ends |
  |---|---|---|
  | ≤2006 | first Sunday of October | third Sunday of March |
  | 2007 | last Sunday of September | third Sunday of March |
  | 2008+ | last Sunday of September | first Sunday of April |

  `build` uses this statutory table. `verify` derives the same count
  independently from the `zoneinfo` `Pacific/Auckland` day length. The two
  agree on every day from 2000 to 2026. A non-blank cell beyond TPn is fatal.
  Blank cells inside TP1..TPn are skipped (never zero-filled) and counted
  (`interior_blank_cells`); verify fails any month where they exceed 1 %. The
  author-phase probes have none (200004 does, see Flow_Direction above), and their blank TP49/TP50 (and TP47/TP48) cells match the
  DST day lengths exactly. For example, 200003 has 79 rows with 50 periods
  (2000-03-19), 200010 has 79 rows with 46 periods (2000-10-01), and 201909
  has 54 rows with 46 periods.

## Width honesty

| month | values | max | share > 65535 | zeros |
|---|---|---|---|---|
| 200001 | 117,504 | 184,860 | 3.28 % | 45.7 % |
| 200703 | 81,902 | 189,600 | 8.67 % | 38.5 % |
| 201304 | 79,262 | 196,537 | 10.10 % | 45.2 % |
| 202004 | 77,868 | 197,091 | 4.06 % | 41.8 % |
| 202301 | 80,352 | 194,115 | 3.02 % | 34.3 % |
| 202608 | 81,840 | 125,764 | 4.09 % | 32.0 % |

Over the full 319-sample build: global max 209,386 kWh; 1,600,608 values
(6.0 %) exceed 65535; the per-month share above 65535 runs from 0.27 % to
14.3 % (median 5.8 %); no month stays entirely inside uint16.

Every probed month has values above uint16, from the 200-410 MW thermal units
(Huntly UN5, Otahuhu B, Stratford) and the large hydro units. uint32 is the
natural unsigned container; the values would fit in 18 bits, but 24-bit is
not a standard width. `build_stats.json` and verify report:

- the per-sample minimum, median and maximum share of values above 65535;
- the list of any month that stays entirely inside uint16.

verify also fails the recipe if fewer than 1 % of all values exceed 65535.

## Pinning and integrity

`sources.tsv` comes from the container listing taken on 2026-12-23 (see
`discover.sh`). It pins every file's Content-Length, ETag and Last-Modified,
plus the base64 Content-MD5 for the 232 kept files whose listing carries one
(200001..201807 and 201902..201912, minus 201609 and 201711). The other 87 files (201808..201901 and
202001..202609) have no listing MD5.

`download.sh` then:

1. checks the size and the response ETag;
2. verifies the MD5 when one is pinned;
3. fully validates each file with the build parser;
4. records each file's SHA-256 in `download_plan.tsv`.

Transfers use `curl -C -` with `--speed-limit 1024 --speed-time 120` and no
`--max-time`.

`build` records each source SHA-256 in `samples.jsonl`. `verify` recomputes
it, re-derives every sample byte-for-byte with an independent line-split
parser (`struct '<I'`), and checks:

- index fields and the manifest totals;
- month coverage (200001..202609 minus the two excluded months);
- non-degeneracy: at least 40k values, at least 1,000 distinct values, zero
  share at most 75 %, and no duplicate payloads.

## Scripts

- `discover.sh`: re-lists the container and diffs it against `sources.tsv`.
  Documentation only.
- `download.sh`: fetches and validates the 319 pinned CSVs into
  `$DATA_DIR/downloads/<id>/csv/`.
- `build.sh`: runs `scripts/emi_unitgen.py selftest` and then `build`
  (local files only). Output goes to
  `$DATA_DIR/samples/<id>/unit_generation_kwh_u32/YYYYMM.bin` and
  `$DATA_DIR/index/<id>/samples.jsonl`.
- `verify.sh`: runs `scripts/verify_unitgen.py`.

Logs are written to `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.

## Known limitations

- The fleet is moderately small (54-79 units), so consecutive months repeat
  the same unit set. The 27-year span still covers commissioning and
  retirement (Otahuhu B, Huntly units, New Plymouth, Whirinaki) and very
  different hydrology years.
- Row order is the publisher's: POC block, then date, then unit. Consecutive
  rows are therefore different units on the same day, and a unit's days are
  not contiguous inside a sample.
- Gen_Type `I` rows are dropped rather than kept, which leaves out Genesis
  in 200706..200803 (43 instead of about 55 units).
- Two months (201609, 201711) are missing from the monthly sequence because
  of their non-integral Genesis cells.
