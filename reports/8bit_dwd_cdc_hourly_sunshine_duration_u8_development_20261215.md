# DWD CDC hourly sunshine duration uint8 development

## Outcome

Accepted `dwd_cdc_hourly_sunshine_duration_u8` from the quality-controlled
annual `historical/` version of DWD's Climate Data Center hourly sunshine
product.

This is the first hourly sunshine-duration family at any width. The only
sunshine material in the local or downstream corpus is
`noaa_ghcn_daily_tsun_by_station` / downstream `ghcn_tsun`: daily totals at
int16 from a different archive. The one other DWD recipe,
`dwd_radolan_rw_precip_i16`, is radar precipitation grids. Novelty kind:
`new_source`.

## Source and rights

- Source: `https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun/historical/`.
  The zips are dated 10-Jun-2026 and the data run to 2025-12-31.
- Selection: the stations whose `bis_datum` in
  `SD_Stundenwerte_Beschreibung_Stationen.txt` is 2020 or later. That is 289
  of 636 listed hist zips, 247,703,364 bytes, pinned by name and exact size in
  `scripts/pinned_files.tsv`. Listing drift is refused unless explicitly
  allowed.
- DWD publishes no checksums. `download.sh` therefore checks zip CRCs,
  members, the product header and the station id, and records a sha256 per
  zip in `download_inventory.tsv`.
- License: CC BY 4.0. `Terms_of_use.txt` (sha256 `85a0a576…`) states "The
  Creative Commons BY 4.0 - Licence "CC BY 4.0" apply". The product
  description PDF v24.03 (sha256 `951994ff…`) for "Hourly station
  observations of sunshine duration for Germany" repeats this under
  COPYRIGHT.
- Access is anonymous HTTPS. The data are fixed-station weather observations,
  with no personal data.

## Shape and conversion

- Natural record: one station's `produkt_sd_stunde_*.txt` record, restricted
  to the electronic SONIe era. One sample per station, in native hourly order.
- Days are kept only when DWD's own metadata place them in both regimes, and
  in no conflicting interval of either kind:
  - device history (`Metadaten_Geraete_…`): a SONIe interval (base, e2 or e3)
    with Messverfahren "Sonnenscheindauer, elektr.";
  - data-source history (`Metadaten_Parameter_…`): the SYNOP-derived interval
    with "Stundenwerte in UTC" (2001-04 onward).
- This excludes Campbell-Stokes (0.1 h lattice), SCAPP, CSD3, CMP22
  pyranometers, unknown devices and pre-2001 true-solar-time data.
- Hours are 03..20 UTC. `-999` values are dropped and missing hours are not
  inserted.
- Each kept `SD_SO` decimal is an exact integer 0..60 and is written as
  `int(SD_SO)` uint8, with no scaling or fill.
- A per-calendar-year guard drops station-years whose 1..59 values are mostly
  on the 6-minute lattice. Stations with a non-integer value, fewer than 1,000
  values or degenerate histograms are excluded.

## Accepted output

| Item | Value |
|---|---|
| Stations planned | 289 |
| Stations kept (primary samples) | 276 |
| Primary values | 26,530,653 |
| Primary bytes | 26,530,653 |
| Minimum sample | 7,380 values |
| Median sample | 105,413 values (index median 105,452) |
| Maximum sample | 162,040 values |
| Aggregate sha256 (samples concatenated in path order) | `54a07d8c9db5066a5c8da394cd3b2142ead5033973931441e090d9bc6f053f42` |

Excluded stations (13):
- 12 have no SONIe days in the SYNOP/UTC era: 00342, 00403, 01503, 02485,
  03268, 04177, 05109, 07367, 07368, 07370, 13674, 15000.
- 02023 has one non-integer value (`1.88`).

Row accounting over all 78,228,013 product rows:

| Rows | Count |
|---|---|
| Outside the kept regime | 51,555,756 |
| Hours outside 03..20 | 961 |
| `-999` | 2,882 |
| Lattice-guard drop (06197 / 2000) | 1,222 |

Value statistics:
- Zero fill 0.582 overall; per station 0.536..0.630.
- 60 share 0.130.
- All 61 values occur in every station.
- SONIe revisions agree:

| Revision | Values | Zero fraction | 60 fraction | 1..59 values off the 6-min lattice |
|---|---|---|---|---|
| base | 19.76 M | 0.588 | 0.125 | 0.859 |
| e2 | 2.36 M | 0.562 | 0.148 | 0.862 |
| e3 | 4.41 M | 0.564 | 0.142 | 0.862 |

Strict v2 verdict: OK. The nearest family is the accepted
`movebank_jfpetrel_intigeo_wet_count_u8`, at fdist 0.3386, d_bf 0.30 and
c_top3 0.35. There are no redundant series, sibling clones, fill warnings or
interleave warnings.

Known residuals, accepted as negligible:
- 16 station-months since 2001 still sit mainly on the 6-minute lattice:
  8,268 values (0.031%). Of these, 3,020 have an off-lattice share below 0.4,
  including 1,402 values at 06197 for 2001-01..03. DWD's metadata labels that
  period SONIe from 2000-10-12, and the per-year guard keeps it because the
  rest of 2001 is genuine 1-minute data. All of these values are integer
  minutes in the same unit.
- Stations that closed before 2020 are not included: 143 zips ending
  2002..2019, 89 MB. A future revision could take them.

## Judge checks

- I ran `python3 tools/autocollect/gate.py staging/dwd_cdc_hourly_sunshine_duration_u8`:
  PASS, no warnings.
- I ran `bash staging/dwd_cdc_hourly_sunshine_duration_u8/verify.sh` myself:
  "verify ok" with samples=276 and values=26530653. The independent csv and
  merged-interval re-derivation matched byte for byte.
- I confirmed `build.sh`, `sunshine.py` and `verify_sun.py` make no network
  calls and contain no credentials.
- Bytes, inspected with stdlib Python under `/tmp/autocollect/`:
  - Six samples looked plausible: daily blocks of 18 hours with runs of 0 and
    60 and partial hours between, max 60, 61 distinct values, zlib-9 ratio
    about 2.8..3.0.
  - No duplicate samples.
  - Hours 03..20 each have about 1.474 M values.
  - QN_7 is 10 for all but 227 values.
- Re-ran the build's eligibility logic per station-month to measure residual
  6-minute-lattice pockets (numbers above).
- Verified the sha256 of `Terms_of_use.txt` and the description PDF locally.
  I extracted the PDF text and confirmed the CC BY 4.0 statement, `SD_SO` in
  minutes and the `-999` missing code.
- `novelty.py` with the URL, terms, type, instrument and archive: no prior
  hourly sunshine family. Closest are GHCN daily TSUN at int16 and the DWD
  RADOLAN radar grids from the same host.
- Scope check from the local listing: 289 zips end 2020 or later, 143 end
  2002..2019 and 204 end before 2002.
