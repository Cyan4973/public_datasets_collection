# dwd_cdc_hourly_wind_direction_decadeg_u8

Hourly mean surface wind direction at German DWD (and partner) stations, from
the DWD Climate Data Center product *Hourly mean value from station
observations of wind speed and wind direction for Germany* (v24.03,
`observations_germany/climate/hourly/wind/historical/`, annual version of
2026-06-10). One uint8 sample per station: column `D` of
`produkt_ff_stunde_*.txt`, stored as `D / 10`, in native time order.

- License: CC BY 4.0 (`Terms_of_use.txt`, and the COPYRIGHT section of the
  dataset description PDF). Attribute Deutscher Wetterdienst.
- Source: 453 station zips, 593,152,725 bytes, pinned by name and size in
  `scripts/pinned_files.tsv` (2026-12-24 listing).
- Output: `samples/<id>/wind_direction_decadeg_u8/station_<id>.bin`, one byte
  per valid hour, values 0..36.

## Value semantics

| stored | source D | meaning |
|---|---|---|
| 0 | 0 | calm (in the probe, 4,109 of 4,128 D = 0 rows at Potsdam have F = 0.0) |
| 1..36 | 10..360 | direction the wind blows from, 36-point rose; 36 = north |
| dropped | 990 | variable / undefined direction (WMO SYNOP dd = 99 times 10). In the probe these rows are light winds (F mostly 0.6..2 m/s), mostly in the 1970s-1990s |
| dropped | -999 | missing (documented in the description PDF) |

The v24.03 description defines D in degrees with missing value -999 but does
not mention calm or 990. The meanings above come from the data (D = 0 goes
with F = 0, and 990 with light winds) and from the SYNOP coding conventions.
No value is remapped: 0 and 36 stay distinct as published. The full archive
contains exactly 4 other values among 113M lattice rows (13, 28, 3 and 223
at stations 01078, 01303, 02483 and 05371, all in 1996-1997). These are
isolated keying errors, so they are dropped and counted
(`rows_off_lattice_dropped`). More than 3 in one station, more than 20
overall, or any non-integer text makes the build fail.

## Era / lattice homogeneity

Each zip's `Metadaten_Parameter_ff_stunde_*` file says "36-teilige Windrose"
(36-point rose) for every era of the probed stations: analogue chart
registrations until the early 1990s, then automatic stations (MIRIAM/AFMS2,
then AMDA from 2003). The data do not always agree. In a 7-station probe
(00003, 00691, 01048, 02014, 03987, 05792, 19207), per-year histograms showed
the 36-point lattice (all 36 non-calm codes, about 50% of them odd) in every
year except Potsdam (03987) 1967-1970. Those years use only the 16 even codes
2..32, a coarser rose rounded to 20 degrees. Most station records only have
direction from the 1970s on; earlier hours are -999.

So the build checks each station's calendar year of valid values and keeps
the year only if:

- it has at least 100 non-calm values;
- the odd-code share of the non-calm values is between 0.25 and 0.75 (an
  even-only 16-direction or 8-direction rose gives about 0);
- every code 1..36 occurs, if the year has at least 4,000 non-calm values (a
  32-point rose rounded to 10 degrees would leave codes empty);
- at least 30 distinct codes 1..36 occur, if the year has 1,000-3,999
  non-calm values (reason `missing_codes_small`).

Failing years are dropped whole and listed per station in the index
(`years_dropped`) and in `filtered/<id>/ingest_stats.json`.

The year test cannot see short coarse-rose spells inside an otherwise
36-point year. So, inside kept years, a station month (`MESS_DATUM[:6]`) with
at least 300 non-calm values is dropped when its odd-code share among codes
1..36 is outside 0.15..0.85. These are even-only months (20-degree rose, odd
share about 0). They are counted per station (`months_odd_share_dropped`,
`values_odd_share_dropped`) and listed in `ingest_stats.json`
(`odd_share_months_dropped`).

Together the year and month tests keep one regime: a 10-degree lattice with
the calm code 0. Calm is much more frequent
in the analogue era (up to 18% of hours at Dresden in the 1970s) than after
automation (about 0%). This is a change in reporting within the same code
set, and it is kept as published.

Realized on the full archive: 324 station years at 53 stations are dropped,
removing 2,671,657 values (2.4%). They break down as 298 `missing_codes`,
20 `odd_share`, 4 `too_few_noncalm` and 2 `missing_codes_small`. The
`odd_share` drops are mostly
even-only years: 03987/03988 Potsdam 1967-70, 02201 1965-66 and 04549 1977.
A few have a skewed odd share below 0.25 (03256 1986-89, 03925 1999-2001).
Many `missing_codes` years show the half-lattice gap pattern of a coarser
rose (e.g. 00183 1973-78, with 11-20 codes absent). About 41 years miss only
one code, usually at a sheltered site (e.g. 00125 2009-12, one southern
code). Those are probably genuine 36-point years that the rule drops
conservatively. The 2 `missing_codes_small` years are 02201 1979 (11 codes
absent) and 05665 1994 (24 absent). The month test drops 45 months at
17 stations, 31,479 values, e.g. 04225 2002-09..2003-03, 01011 2005-11..2006-03,
03905 2003-08..12, 13900 1999-07..12, 02349 1994-10..12 and 03925
1996-04/05/11/12. 1950s/1960s years with direction are rare; the output
spans 1967-01-01 to 2025-12-31.

## Selection

All 453 stations, processed in ascending station id order (the plan order).

Cross-station duplicate months: some stations republish another station's
record. Station 03988 (Potsdam Saekularstation) has exactly the same
(MESS_DATUM, D) values as 03987 for 1967-1988, 1990-1991 and 1992-01..07.
So every kept station month with at least 100 values (after the year and
month tests) is keyed on its exact ordered sequence of (MESS_DATUM, code)
pairs. If an earlier, emitted station already emitted that key, the month is
dropped from the later station. Counts per station are in the index
(`months_duplicate_dropped`, `values_duplicate_dropped`). The
(station, earlier station, month) triples are in `ingest_stats.json`
(`duplicate_months_dropped_station_earlier_month`). Realized: 257 months,
186,504 values: 247 months 03988 vs 03987 (1971-1988, 1990-1991,
1992-01..07; 1967-1970 already fail the year test; 03988 keeps 96,290
values: 1989 and 1992-08 onward), 4 months 04393 vs 01963 (1976), 2 months 02483 vs 02482 (1979),
2 months 03954 vs 02565 (1978-80), 1 month 02115 vs 01963 (1977) and
1 month 04919 vs 01963 (1981).

Then, on what remains, a station is kept with at least 1,000 values, at
least 10 distinct codes, and no code at 80% or more.

Realized: 437 samples and 110,426,963 bytes; per station min 2,152,
median 237,861, max 480,026 values. 16 stations are excluded. 14 of them
have no lattice-passing year (e.g. 05289, 19580, 19581: short, coarse-rose
records; 02201 joins them after its 1979 `missing_codes_small` drop), and
02738 and 19576 have fewer than 1,000 values. Overall
the code histogram peaks at 24 (240 degrees, south-west). The highest
single-code share within a station is 0.212. The calm fraction per station
reaches 0.164. Dropped rows: 15,276,272 with -999, 542,296 with 990,
4 off-lattice.

## Scripts

- `download.sh`: fetches terms, both description PDFs (hash-checked,
  warn-only), the station list and the listing. It re-derives the zip list
  (`scripts/discover.py`) and refuses drift from the pin unless
  `ALLOW_LISTING_DRIFT=1`. Then it downloads every zip resumably and
  validates each one: CRC, product and parameter members, product header,
  station id. It writes `download_inventory.tsv` with sha256 values.
- `build.sh` → `scripts/wind.py build`: reads only the `produkt_ff_stunde_*`
  member. F (speed) and QN_3 are never emitted.
- `verify.sh` → `scripts/verify_wind.py`: an independent csv-module
  re-derivation with the same policy (year, month and duplicate-month tests).
  It compares bytes, sha256, index min/max and the manifest totals. It also
  fails if any two emitted samples still share an identical station month
  (at least 100 values).

## Known limitations

- Dropping -999/990 hours, lattice-failing years and months, and duplicate
  months removes time continuity.
  A sample is the concatenation of valid hours.
- Timestamps switch from MEZ to UTC in 2002-2003 (per the parameter
  metadata). Values are unaffected, and the order stays strictly increasing,
  which the build checks.
- The DWD archive is already well represented at 8 bits (cloud cover, ww,
  cloud genus, sunshine, Beaufort force, snow depth, ...). Wind direction is
  a new quantity among them. The nearest file-level relative is
  `dwd_cdc_subdaily_wind_force_beaufort_u8`, which uses the separate
  subdaily `wind` product and the FK_TER force, not direction.
