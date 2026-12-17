# NOAA NDBC DART tsunameter BPR water-column height (15-min, mm, int32)

Seafloor bottom-pressure-recorder (BPR) water-column height from the NOAA
National Data Buoy Center DART (Deep-ocean Assessment and Reporting of
Tsunamis) historical archive, <https://www.ndbc.noaa.gov/data/historical/dart/>.

## Source

- One gzip text file per station-year, `<station>t<year>.txt.gz`. The
  2026-12-16 listing had 1,175 files. All 1,175 returned HTTP 200 to HEAD.
- Downloaded: **1,149 files from 107 stations, 2003-2025**. That covers every
  5-digit WMO DART station and the 7-digit partner DARTs that NDBC
  redistributes (e.g. `5401000` NZC Offshore Gisborne Hikurangi, 3545 m;
  `3202520` San Cristobal Galapagos, 3650 m).
- Realized output: **1,082 samples from 100 stations, 2003-2025**. Seven of
  the downloaded stations (32025, 46010, 46451, 46452, 46483, 54010, 55010)
  publish only `9999.000` sentinel T=1 rows and contribute no sample.
- Excluded: the 26 files of the engineering test buoys `dartp`, `dartq`,
  `dartr`, `darts`, `dartt` and `dartu`. Their station pages name them
  "Test", and their water column is about 11 m. That is a shallow regime at a
  different scale, not deep-ocean BPR data.
- `sources.tsv` pins each file name with its exact byte size (HEAD
  `Content-Length`) and ETag. Total: 144,770,312 bytes.

File layout:

```
#YY  MM DD hh mm ss T   HEIGHT
#yr  mo dy hr mn  s -        m
2015 01 01 00 00 00 1 5823.585
```

The `T` column is the record type:

- `T=1`: 15-minute standard mode.
- `T=2`: 1-minute event mode.
- `T=3`: 15-second event mode.

Event-mode rows are interleaved with the T=1 rows. In the probes they made up
5-55% of the rows in some files.

Header layouts. 1,124 files use the two-line header shown above. 25 older
files, from 2003-2006 deployments (e.g. `46401t2003`, `21413t2006`), use a
single legacy header line `YYYY MM DD hh mm ss T   HEIGHT` with no units line.
One of them uses CRLF line endings. Both layouts have the same 8 data columns.
The validator and both parsers accept exactly these two layouts and reject
any other.

## Conversion

- Keep `T == 1` rows only, in source row order: one cadence, one series.
- `HEIGHT` must match `^-?\d{1,5}\.\d{3}$`. The token becomes an exact
  integer in mm by dropping the decimal point (`5823.585` → `5823585`), with
  no float round trip. A malformed token or a row without 8 fields is fatal.
  A scan of all 34.0 M downloaded rows found no token outside this grammar.
- Missing values:
  - `9999.000` is the sentinel. `99999.000` also appears, in 10 T=1 rows of
    `41424t2007` and `46405t2004`. Both are dropped and counted as sentinel.
  - Values outside 100-8000 m are dropped as implausible and counted. In the
    full download, 35 files have such T=1 glitches, 3,369 rows in total:
    - near-zero readings, e.g. `0.001` (618 rows) or about 9 m;
    - five-digit readings of about 15.8-16.7 km, 787 of them in `55015t2011`
      and one each in `23218t2023` and `23223t2023`.
    No file loses more than about 4% of its T=1 values this way. Negative
    values appear only in excluded T=2/T=3 event rows.
  - Some short files are entirely sentinel (e.g. `23217t2024`, `32404t2016`:
    2,976 rows each, all `9999.000`).
- Off-year rows. An otherwise-valid T=1 row (it passes the grammar, sentinel
  and plausibility checks) whose year field differs from the file's year
  (`<station>t<year>`) is dropped and counted as `t1_off_year_dropped`. The
  check runs before the duplicate check. Only `46407t2009` is affected: it
  holds a misfiled December 2007 block (2007-12-09..2007-12-30, ~3267 m),
  spliced between 31 Jan and 1 Feb 2009. That block is a verbatim copy of
  rows in the `46407t2007` sample. The block appears twice in the file
  (2 x 2,063 rows), so 4,126 rows are dropped as off-year. Before this rule,
  the first copy (2,063 values) was retained, which added two artificial
  ~14 m level steps, and the second copy was dropped as duplicates.
- Duplicate timestamps. The archive repeats data: 306,154 T=1 rows reuse a
  timestamp already present in their file.
  - 303,254 are verbatim re-sent month blocks. For example, every 2017 file
    repeats 1 Sep-30 Oct 2017 (5,760 rows) after 31 Oct, and `46403t2012`
    repeats June-July 2012.
  - 2,900 carry a different value. Some are re-sent month blocks whose first
    copy was all sentinel (`23218t2023`). Others are redeployment overlaps,
    where the old and the new buoy report at the same timestamps, alternating
    row by row (`32068t2022`: 1592.7 m / 2718.1 m).
  - Policy, identical in build and verify: rows are processed in file order,
    and a valid T=1 row whose timestamp already has a retained value is
    dropped (`t1_duplicate_dropped`, 261,762 rows). The first valid value wins,
    and nothing is sorted. A re-sent block whose first copy was sentinel
    therefore keeps its real second copy. After the off-year and duplicate
    rules, retained timestamps are strictly increasing in every emitted
    sample (`t1_backward_kept` = 0 everywhere). Verify asserts this
    independently.
- Interleaved deployments. In 6 files, an old and a new buoy at different
  depths are interleaved in alternating blocks at distinct timestamps:
  `23227t2016`, `32066t2014`, `32068t2022`, `32069t2022`, `41424t2010` and
  `55012t2016`. That mixes two sensors in one sample, so these files are
  skipped with status `skipped_interleaved_deployments`.
  - The rule counts "persistent level switches": a step of more than 5 m
    between consecutive retained values, preceded by a value within 1 m of
    the old level and followed by two values within 1 m of the new level.
    One-sample spikes and drifting glitch runs therefore do not count.
  - Every emitted file has 0-5 switches (905 files have 0, 164 have 1, mostly
    a single redeployment step). The 6 skipped files have 20-79. A file is
    skipped at 10 or more switches.
  - A few emitted files keep short mixed-level blocks below the threshold.
    They are kept as published: `23223t2023` (~170 values at 2830 m among
    2335 m), `23226t2023` (24 values), `32066t2013` (~300 values), and
    `53046t2012`, which steps through several levels.
  - Single-sample spikes that stay inside the 100-8000 m window, e.g. a
    104.5 m reading in `55015t2011`, are kept as published.
- The values (about 1.5e6 to 5.9e6) need the third byte of the int32, so the
  32-bit width is genuine.

Realized output: **1,082 samples from 100 stations (2003-2025), 27,543,791
values, 110,175,164 bytes**, with a median of 28,606.5 values per sample. Of the 1,149 files, 61 are
skipped below 1,000 values (mostly all-sentinel files) and 6 for interleaved
deployments.

Per-file counts are in `filtered/<id>/file_stats.tsv`, and totals are in
`filtered/<id>/summary.json`. Index rows carry the station, the year, the
min/max, the drop counts and the sha256.

## Verify

`verify.sh` re-parses every source file with a second parser, written
separately from the build parser. It checks that:

- the re-derived int32 bytes are identical to each sample;
- the index fields match, including min/max, drop counts and sha256;
- the skip decisions agree, including the duplicate-drop counts and an
  independent re-count of level switches;
- the off-year and backward-timestamp counts match the index;
- retained timestamps are strictly increasing within every emitted sample;
- each sample has at least 10 distinct values;
- the manifest's `sample_count` and `total_size_bytes` match the realized
  output.

## License

U.S. Government public domain. NDBC is an NWS office, and the NWS disclaimer
(<https://www.weather.gov/disclaimer>) says: "The information on National
Weather Service (NWS) Web pages are in the public domain, unless specifically
noted otherwise, and may be used without charge for any lawful purpose so long
as you do not: 1) claim it is your own ... 2) use it in a manner that implies
an endorsement or affiliation with NOAA/NWS". The accepted NDBC recipes
(`noaa_ndbc_stdmet_historical`, `noaa_ndbc_wave_spectral_density_f64`) rely on
the same basis. The 7-digit partner DARTs, and many 5-digit stations, are
partner-owned: for example 55xxx/56xxx are Australian Bureau of Meteorology,
32401/32402 Chilean Navy SHOA, and 232xx India NIOT. Their NDBC station pages
say only "Owned and maintained by ...", with no contrary notice, and NDBC
redistributes them on the same pages. `download.sh` saves a copy of the disclaimer page, but that
step is informational only and does not fail the download.

## Novelty and risks

- This is the first DART/tsunameter family. The only seafloor-pressure
  family, `ooi_rca_axial_botpt_nano_bottom_pressure_f64`, is 20 Hz psia f64
  from a single site.
- Strict v2 risk: a smooth tidal fixed-point i32 on a large offset could sit
  near other smooth i32 elevation families. The values are not altered to
  avoid this.
