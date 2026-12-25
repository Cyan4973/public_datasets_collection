# DWD CDC hourly station wind direction (uint8) development

## Outcome

Accepted `dwd_cdc_hourly_wind_direction_decadeg_u8` after one repair cycle.

The family is the hourly mean surface wind direction at German DWD and partner
stations, stored as the WMO SYNOP `dd` code (tens of degrees). It is the first
station wind-direction family at 8 bits. Locally, wind direction exists only as
the modelled gridMET u16 grid; elsewhere, station wind direction exists at
other widths (`noaa_isd_lite` u16, downstream NDBC 64-bit). So the novelty is
`new_content_same_modality`, not a new quantity. No other recipe reads the
`hourly/wind` product. The closest DWD recipe, `dwd_cdc_subdaily_wind_force_beaufort_u8`,
reads the separate subdaily product and the force column.

Repair history: the first judge pass found two defects in otherwise sound
material:

- station 03988 (Potsdam Säkularstation) was a verbatim copy of 03987 for
  1967–1992, about 65% of that sample, with 5 smaller copied-month pairs;
- the year-level lattice test let about 38k values of even-only months and
  coarse partial years through.

The repair added three rules:

- an odd-share month test;
- a 30-distinct-code test for years with 1,000–3,999 non-calm values;
- an exact cross-station duplicate-month test, in ascending station order.

Both build and verify implement all three independently, and the realized
output matches the judge's simulation exactly.

## Source and rights

- Source: DWD Climate Data Center, *Hourly mean value from station observations
  of wind speed and wind direction for Germany*, v24.03
  (`urn:x-wmo:md:de.dwd.cdc::obsgermany-climate-hourly-wind`),
  `observations_germany/climate/hourly/wind/historical/`, annual version of
  2026-06-10
- Station zips: 453 (`stundenwerte_FF_<id>_<begin>_<end>_hist.zip`),
  593,152,725 bytes, pinned by name and exact size in `scripts/pinned_files.tsv`
  (2026-12-24 listing). `download.sh` records the sha256 of every zip after
  checking CRCs, members, the header and the station id.
- License: CC BY 4.0. `Terms_of_use.txt` (sha256 `85a0a576…`) states "The
  Creative Commons BY 4.0 - Licence "CC BY 4.0" apply". The dataset's own
  description PDF (sha256 `e909330b…`, Dataset-URL `…/hourly/wind/historical/`)
  repeats it under COPYRIGHT. Attribute Deutscher Wetterdienst.

## Shape and conversion

Each natural record is one station's `produkt_ff_stunde_*.txt` (semicolon CSV
`STATIONS_ID;MESS_DATUM;QN_3;F;D;eor`). Only column `D` is emitted, as
`D // 10` in one uint8, in stored time order. D is always published as integer
degrees on the 10-degree lattice, so this is the lossless WMO `dd` code:

- 0 = calm (it goes with F = 0);
- 1..36 = 10..360 degrees, 36 = north.

0 and 36 are not merged. Rows with D = -999 (missing) or D = 990 (variable)
are dropped and counted, not remapped. The 4 isolated keying errors in the
archive (13, 28, 3, 223) are dropped and counted. F and QN_3 are never
emitted. Missing hours are not filled, so a sample is the concatenation of
the station's valid hours.

Lattice and duplicate rules, in order:

1. Year test (per station calendar year): at least 100 non-calm values,
   odd-code share 0.25..0.75, all 36 codes when the year has at least 4,000
   non-calm values, and at least 30 distinct codes when it has 1,000–3,999.
   Drops 324 station-years at 53 stations, 2,671,657 values.
2. Month test inside kept years: a month with at least 300 non-calm values
   and an odd share outside 0.15..0.85 is dropped. Drops 45 months at
   17 stations, 31,479 values.
3. Exact cross-station duplicate months: in ascending station order, a month
   of at least 100 values whose exact (MESS_DATUM, code) sequence was already
   emitted by an earlier station is dropped. Drops 257 months, 186,504 values:
   247 months of 03988 vs 03987, plus small pairs 04393/02115/04919 vs 01963,
   02483 vs 02482 and 03954 vs 02565.
4. Station thresholds: at least 1,000 values, at least 10 distinct codes, top
   code below 80%.

## Accepted output

- Stations planned: 453; kept: 437. Of the 16 excluded, 14 have no
  lattice-passing year and 2 have fewer than 1,000 values.
- Primary samples: 437
- Primary values / bytes: 110,426,963
- Minimum sample: 2,152 values
- Median sample: 237,861 values
- Maximum sample: 480,026 values
- Date span: 1967-01-01 to 2025-12-31
- Rows dropped: 15,276,272 with -999, 542,296 with 990, 4 off-lattice
- Highest single-code share in a station: 0.212; calm fraction up to 0.164
- Aggregate SHA-256 of all sample bytes concatenated in sorted file order:
  `3cb28cbf9e31fce8217436cdc84d0c84807b19b2d720e7438ea672c056582887`
- Strict v2: OK. best_bf 2.5102 (`zl.delta_int`), gap_pct -2.43. Nearest is
  `tr_ood:ena_fastq_phred_u8` (fdist 0.2449, d_bf 0.120, c_top3 0.300),
  followed by `tr_ood:wind_speed_5s_peak_kt_u8` (0.2517) and
  `knmi_uurgeg_hourly_visibility_vv_code_u8` (0.2556). Redundant, sibling,
  fill and interleave lists are all empty.

### Known residuals (measured by the judge, accepted)

- **Partial-month cross-station copies:** 36,545 values (0.033%) across
  75 station pairs sit in identical runs of at least 72 hours that the
  exact-month key cannot catch: a month differing by one hour, or a copy that
  straddles a month boundary. The largest share in one sample is 3.5%
  (06136 vs 03300). The 03988/03987 copy is gone.
- **Coarse observer practice inside kept years:** about 88.8k values (0.08%)
  fall in months with at least 300 non-calm values that lie almost entirely
  (more than 95%) on a coarser rose:
  - 26 months on the 16-point compass conversion
    {2,5,7,9,11,14,16,18,20,23,25,27,29,32,34,36}, e.g. 00183 1979-01..09
    and 03300 1985;
  - 31 months on multiples of 30 degrees, e.g. 04933 1975, 05371 1975–77
    and 04549 1987;
  - 68 months where the 32-point rose collapses the halfway codes.

  The off-lattice share then decreases continuously through about 250k values
  of compass-biased months that still use all 36 codes. All of these values are
  on the same 10-degree code lattice and in the same unit. They reflect manual
  observer practice, which the DWD description lists among its known
  uncertainties ("change of observing personnel").
- **Constant non-calm runs of at least 48 h:** 36,253 values (0.03%). The
  longest are 519, 487 and 444 hours of code 36 at 02349, 01219 and 05397,
  probably frozen vanes left in the QC'd archive.
- Calm is much more frequent in the analogue era than after automation, and
  timestamps switch from MEZ to UTC in 2002–03. Both are documented in the
  README; values are unaffected.

## Judge checks

- `gate.py staging/dwd_cdc_hourly_wind_direction_decadeg_u8`: PASS, no
  warnings (437 samples, 110,426,963 bytes, median 237,861).
- `verify.sh` run by the judge: exit 0 in 3m47s. Byte-exact independent
  re-derivation of all 437 samples, plus sha256, index min/max and manifest
  totals. Its counts (45 odd-share months, 257 duplicate months, 186,504
  values) agree with the build log.
- `build.sh` and `verify.sh` read only `plan.tsv` and the local zips (Python
  `-I`, no network).
- License read locally: `Terms_of_use.txt` and all 4 pages of the dataset
  description PDF. No credentials in any script.
- Novelty: `novelty.py --url/--terms` (through a /tmp wrapper, because the tool
  crashes on another recipe's bracketed URL), `--vocabulary`, and
  `--type/--instrument/--archive` (0 matches). No other recipe reads
  `hourly/wind`.
- Byte checks (stdlib Python, run from /tmp):
  - content-anchored duplicate scan over all samples (2.82M anchors, 48-value
    keys, runs extended and merged);
  - per-720-value-window odd-share and distinct-code scans;
  - timestamped month classification using the builder's own `process_zip`,
    against the 16-point, 30-degree and 32-point lattices;
  - stuck-run scan;
  - lag-1 persistence, calm, top-code share and size distributions from the
    index;
  - duplicate-sha check.
