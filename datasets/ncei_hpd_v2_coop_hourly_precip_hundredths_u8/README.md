# ncei_hpd_v2_coop_hourly_precip_hundredths_u8

Hourly precipitation totals from NWS Cooperative Observer Program (COOP)
Fischer-Porter weighing-bucket gauges that were upgraded to digital
15-minute recording. The values come from NOAA NCEI's Hourly Precipitation
Data (HPD) v2, rev 02, and are stored as integer hundredths of an inch, one
uint8 sample per station-calendar-year (2010-2025).

- Source: https://www.ncei.noaa.gov/data/coop-hourly-precipitation/v2/
  - POR archive `HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz`,
    335,205,662 bytes. It has one CSV per station, 21,282,798,728 bytes
    uncompressed (about 63x). The sha256 recorded at download (NCEI publishes
    none) is
    `702a6f8830daca75790c44e7f0da65bcb6d72f61ce40947fc63b204257bad930`.
  - Station inventory `HPD_v02r02_stationinv_c20261208.csv.gz`: 2,116
    stations, Sample_Interval = 15 min for all of them.
  - Format readme `doc/readme.csv.txt`.
- License: U.S. Government public domain (NOAA/NCEI federal work). The NCEI
  ISO record `gov.noaa.ncdc:C00988` has useConstraints that only ask for a
  citation ("Cite as: Wuertz, David; Lawrimore, Jay; and Korzeniewski, Bryant
  (2018). NOAA Cooperative Observer Program (COOP) Precipitation Data -
  Hourly, Version 2 ... doi:10.25921/p7j8-2170") and add liability
  disclaimers ("NOAA and NCEI make no warranty, expressed or implied ...").
  It sets no use restriction. `download.sh` fetches the record and checks
  that the DOI and the disclaimer are present.

## Material and homogeneity

- Quantity: HPCP, the liquid-equivalent precipitation per clock hour in local
  standard time. One count is 0.01 in. NCEI derives it from the four
  15-minute bucket-level totals of the digital recorder (source flags
  `S1='H'`, `S2='C'`). Rev 02 sets an hour to missing (-9999) unless all four
  15-minute values exist.
- One lattice and one generation process. Every hour of a kept station-year
  must come from the digital recorder. Station-years that touch the legacy
  DSI-3240 punched-tape source (`S1='4'`, engineered 0.10 in resolution, with
  multi-hour accumulations) are excluded whole.
- `S1='H'` alone does not guarantee the 0.01-in lattice. Some digital-flagged
  stations still quantize to 0.10 in. The ISO record's useLimitation warns
  about 0.10-in gauge accuracy, and the judge's byte inspection found 43 such
  station-years in OR, WA and CA: every hour has `S1='H'`/`S2='C'`, yet their
  wet hours are almost all multiples of 10. The coarse-lattice test (rule 8
  below) removes them. Within the kept set, the largest share of wet hours
  that are multiples of 10 is 0.076, and every excluded station-year has
  0.83 or more, so the 0.5 threshold sits in an empty gap.
- Climate regimes vary across samples (arid Southwest versus Gulf coast
  versus Pacific Northwest), but instrument, unit, lattice and process are
  the same. No calendar, station or coordinate helper series is emitted; the
  state, year and drop counts are only index metadata.

## Station-year policy (`scripts/hpd_build.py`, re-implemented in `scripts/hpd_verify.py`)

A station-year in 2010-2025 is kept only if all of the following hold:

1. Every hour, present or missing, has a blank measurement flag (MF) and a
   blank quality flag (QF). This rules out accumulation flags `a . A`,
   DSI-3240 carry-over flags `g Z`, trace `T`, and every QC flag
   `X N Y K G O Z A M D Q q R`.
2. Every present hour has `S1='H'` and `S2='C'`. A missing hour may have
   `S1` = `H` or blank.
3. Present values are integers 0..255. A value above 255 (2.55 in in one
   hour) excludes the whole station-year; it is never clipped. A negative
   value other than -9999 also excludes it.
4. `DlySum` equals the sum of the present hours on every row that has a
   present hour (an integrity check; DlySum leaves out QC-flagged hours, and
   those years are already excluded by rule 1).
5. Dates are valid and unique.
6. At least 98% of the year's hours (8,760 or 8,784) are present.
7. At least 10 hours are nonzero, with at least 2 distinct values. This
   rejects stuck or all-zero gauges.
8. Coarse lattice (`coarse_0p10_lattice`): this test runs only on
   station-years that pass rules 1-7. Compute
   m10 = #(present hours with v > 0 and v % 10 == 0) / #(present hours with v > 0).
   If m10 >= 0.5, the station-year is excluded whole. verify.sh also asserts
   that every emitted sample has m10 < 0.5.
9. Cross-station duplicates. Upstream HPD sometimes files the same gauge
   record under two StnIDs, occasionally in different states. After rules
   1-8, every kept sample b gets an alignment-free storm-onset signature
   S(b) = { b[i:i+24] : 1 <= i <= len(b)-24, b[i] > 0, b[i-1] == 0, at least
   3 of the 24 values nonzero }. It is alignment-free because dropped hours
   and different UTC offsets shift positions. For every same-year pair,
   shared = |Sa & Sb| / min(|Sa|, |Sb|). If shared >= 0.5, the sample whose
   StnID sorts later is dropped (`duplicate_of:<StnID>` in
   `build_stats.json`). The build uses an inverted index on (year, window).
   verify.sh uses a separate all-pairs comparison: keep the earliest StnID
   and drop any later same-year sample that shares >= 0.5 with a kept one.
   It then asserts that no remaining same-year pair reaches 0.5 and that no
   sha256 repeats in the index.

Missing hours (-9999, or days with no row at all) are dropped, never filled.
A sample is therefore the present hours of the year in date-then-hour order,
and its length L satisfies ceil(0.98*H) <= L <= H. The index records
`missing_hours_dropped` per sample. The same convention is used by the
accepted `dwd_cdc_hourly_sunshine_duration_u8` recipe.

Why 98% rather than 100%: in range-GET probes of 10 station CSVs (2017-2025),
only about 10% of full station-years had zero missing hours. Rev 02 marks an
hour missing whenever one of its four 15-minute readings is absent, so
scattered single-hour gaps are common. At >= 98%, about 45% of station-years
qualify.

## Probe evidence (2026-12-20)

- Tails of 10 station CSVs (AL, AZ, CA, CO, FL, LA, NY, TX, WA): all 553,224
  hourly groups had `S1='H'` and blank MF. QF was non-blank 5 times (`O`,
  `G`). S2 was `C` except on missing hours.
- The first tar member (American Samoa, AQC00914902) has the same 131-column
  header, dates are sorted and unique, and line endings are `\n`.
- Early Strict v2 check on 30 qualifying probe station-years: verdict OK.
  The nearest family is `tr_ood:bbs_stop_count_u8` at fdist 0.32 (clone
  threshold 0.15), with d_bf 0.8% and c_top3 9%, so not a clone. Mode share
  is 0.969 (zeros), which triggers the fill warning.
- In probe station-years that otherwise qualified, values > 255 occurred in
  3 of about 30 (FL, LA), matching the expected Gulf/Southeast bias.
- Full scan of the downloaded archive (36,702,987 data rows; the member
  count is in `download_inventory.tsv`): 187 stations write NAME as an empty *unquoted*
  field (`"USC00018325",,"31.8351",...`) in 2,504,553 rows. NAME is the only
  field that ever appears unquoted. The build re-quotes it before its byte
  split, the download check accepts `"<StnID>",` as the row prefix, and
  verify parses with `csv.reader`, which handles both forms. These stations
  are kept; the NAME column is never used.

## Fill warning (zeros)

Zero is the dominant value (about 90-97% of hours). Each zero is a real
"no precipitation in this hour" measurement from a working gauge, not fill,
padding or a missing-value sentinel: missing hours are dropped. The build
reports the per-sample nonzero fraction (min / p10 / median / p90 / max) in
`filtered/<id>/build_stats.json` and per sample in the index.

## Overflow and selection bias

Station-years with any hour above 2.55 in are excluded rather than clipped.
This removes a few percent of the qualifying population, concentrated in
the Gulf coast, the Southeast and the tropical territories (PR, Guam,
American Samoa). `build_stats.json` records
`overflow_only_station_years_by_state` (dropped only for overflow) and
`overflow_any_station_years_by_state`. The realized counts are below.

## Realized output

Build of 2026-12-20 (`filtered/<id>/build_stats.json`):

- 11,426 samples from 1,733 stations (51 states and territories), 99,920,857
  bytes (= values). The archive has 2,116 members. 2,080 stations have rows
  in 2010-2025, giving 27,378 station-years with rows. 11,439 station-years
  pass rules 1-8, and the duplicate step (rule 9) removes 13 of them.
- Kept per year: 2010: 12, 2011: 34, 2012: 65, 2013: 355, 2014: 945,
  2015: 1,008, 2016: 989, 2017: 963, 2018: 897, 2019: 892, 2020: 851,
  2021: 829, 2022: 885, 2023: 929, 2024: 940, 2025: 832. Few years before 2013 qualify because the digital
  (`S1='H'`) upgrade of the network was rolled out during 2012-2014; before
  that, station-years contain legacy DSI-3240 hours and are excluded.
- Excluded station-years, attributed to the highest-priority reason (order:
  source, flags, value range, DlySum, coarse lattice, completeness,
  degeneracy): incomplete (< 98%) 7,657, legacy or other source 6,652,
  quality flag 1,208, overflow > 255 379, coarse 0.10-in lattice 43.
  Counting every reason that applies: incomplete 12,937, QF 6,962, legacy
  source 6,652, MF 6,225, DlySum mismatch 2,016, overflow 823, degenerate 205,
  coarse lattice 43 (the coarse test runs only on otherwise-qualifying
  station-years).
- Coarse 0.10-in lattice (rule 8): 43 station-years from 18 stations, WA 26,
  OR 14, CA 3. The stations are USC00042239 (CA); USC00352800, USC00354008,
  USC00354276 and USC00354824 (OR); and USC00451277, USC00451457,
  USC00451934, USC00452984, USC00453710, USC00454486, USC00454999,
  USC00455224, USC00456295, USC00457709, USC00457773, USC00458715 and
  USC00458838 (WA). Their m10 is 0.827-1.000 (41 of the 43 are at
  >= 0.998); the kept maximum is 0.076.
- Cross-station duplicates (rule 9): 13 drops. Byte-identical pairs:
  USC00248101 2017-2022 = USC00247610 (MT, 6 years) and
  USC00127935 2020 = USC00125407 (IN), shared 1.000. Near-identical pairs:
  USC00098974 2014 ~ USC00012675 (GA/AL, 0.993), USC00446955 2014/2015/2016 ~
  USC00319555 (VA/NC, 0.990/0.974/0.975), USC00515758 2018 ~ USC00048917
  (HI/CA, 0.985) and USC00454154 2019 ~ USC00358717 (WA/OR, 0.809). The
  highest remaining same-year pair is 0.208, so 0.5 sits in a wide gap. This
  run's shared values (0.809-1.000) differ slightly from the judge's
  (0.746-0.985), probably because of window-definition details, but the 13
  dropped station-years are identical.
- Overflow: 823 station-years have at least one hour > 2.55 in. For 209 of
  them, overflow was the only reason for exclusion: TX 35, FL 29, KS 17,
  MO 15, IL 12, AL 11, OK 10, AR 9, IA 9, NC 7, LA 6, MS 6, other states
  <= 4 each. Counting every overflow year, the largest are TX 135, FL 67,
  HI 52, PR 38, KS 38, MO 37. So the kept set under-represents the most
  intense convective and tropical rain, mainly in the Gulf/Southern Plains,
  Hawaii and Puerto Rico.
- Sample length: min 8,585, median 8,760, max 8,784. 5,585 samples
  (48.9%) have no missing hour.
- Zero share: 0.928. Per-sample nonzero fraction: min 0.0067, p10 0.039,
  median 0.069, p90 0.106, max 0.343. The wettest samples are windward
  Hawaii (USC00512595, 2021) and the Oregon/Washington coast. All 256 byte
  values occur; 17,006 values are >= 100 (1 in/h) and 927 are >= 200.
- Strict v2 (local run on the pre-repair 11,482-sample build, before 56
  samples were removed; `tools/autocollect/strict_v2.py gate`): verdict OK.
  zl.sparse_num gives best_bf 10.38. The nearest neighbor is
  `tr_ood:bbs_stop_count_u8` at fdist 0.266 (clone threshold 0.15), with
  d_bf 1.7%. The fill warning (mode share 0.978 on the sampled bytes) is
  expected; see above. There are no sibling or interleave warnings.

## Nearest corpus families

- `noaa_isd_lite` `isd_precip1h`: hourly precipitation from ASOS/AWOS airport
  stations, int16 tenths of a millimetre with a -9999 sentinel, 46
  station-years. It is the same physical quantity, but a different network
  and gauge, a different unit lattice and a different width.
- `noaa_ghcn_daily_prcp_by_station`: daily totals, int16.
- `open_meteo_hourly_precipitation`: model reanalysis, float32.
- `dwd_cdc_hourly_sunshine_duration_u8`: same sample shape (station-year,
  hourly, u8, mostly zeros at night), different quantity.

## Files

- `download.sh`: fetches the archive (resumable), inventory, readme and ISO
  record. Pins sizes (and sha256 for the inventory), runs gzip -t, and
  streams the tar to check member names and every CSV header. Records the
  archive sha256 in `downloads/<id>/download_inventory.tsv`.
- `build.sh` -> `scripts/hpd_build.py`: streamed build (no extraction),
  samples, `index/<id>/samples.jsonl`, `filtered/<id>/build_stats.json`,
  `filtered/<id>/station_years.tsv`.
- `verify.sh` -> `scripts/hpd_verify.py`: independent csv.reader
  re-derivation. Checks bytes, the qualifying set, length bounds,
  non-degeneracy, the coarse-lattice and duplicate rules (independent
  all-pairs implementation), sha256 uniqueness, the index and the manifest
  totals.
