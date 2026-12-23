# USGS HVO Kilauea HOVL continuous relative gravity (raw mGal), float64

Raw, unfiltered relative gravity streamed at about 1.86 Hz by station HOVL on the
east rim of Halema'uma'u Crater, Kilauea. The instrument is a LaCoste & Romberg
G-721 spring gravimeter with Aliod-100 electronic feedback. The data come from
USGS data release doi:10.5066/P9PP5LX1 (Poland, 2020; ScienceBase item
`5f73e77082cef8d1839962c7`). Each sample is the complete gravity column of one
GPS-timed hourly CSV, stored as little-endian IEEE-754 float64.

## Source and license

- ScienceBase item JSON (live): names, sizes and MD5s of the 12 station-year
  zips, the data dictionary and the FGDC metadata.
- The data are a USGS-authored U.S. Government work in the public domain. The
  FGDC metadata has `<accconst>none</accconst>` and `<useconst>none</useconst>`,
  and says "approved for release and publication by the U.S. Geological Survey".
  USGS asks to be acknowledged.
- The data dictionary (`.docx`) says: "Column 2: Gravity (milligals)" and
  "These data are the raw unfiltered output of the gravimeters. They have not
  been corrected for solid Earth tides or other factors." From 2013 on, files
  are hourly with GPS-controlled timestamps. The 2010-2012 files are daily,
  their datalogger clock was not GPS-controlled, and some days have several
  files.

## Scope

| resource | bytes | MD5 | content |
|---|---:|---|---|
| HOVL_2015.zip | 160,826,598 | f00c8408830d5bdad0e11275257cd2fe | 3,888 hourly CSVs, 2015 |
| HOVL_2016.zip | 18,794,899 | e655f6149b223a5572af46fbe3708ffc | 363 hourly CSVs, 2016-01-01..01-16 |
| HOVL_2018.zip | 47,533,012 | 4ab97f4ceef1f2dc5db3131c548268e7 | hourly CSVs, 2018 until the station was destroyed on 2018-05-15 |

Station and years were chosen as follows:
- Only one instrument is used (HOVL / G-721). PUOC uses a different meter
  (G-615) with its own offset and drift, so it is not mixed in.
- 2010-2012 are excluded because they are not GPS-timed.
- 2013-2014 (383 + 415 MB) are left out to bound the download. They are the
  obvious extension if more volume is wanted.
- 2017 does not exist (the instrument was not functional).

The download is 227.2 MB. The realized output is 3,805 hourly samples
(2015: 2,815; 2016: 334; 2018: 656), 25,310,629 values, 202,485,032 bytes of
float64, median 6,695 values per hour, global range -50.000 to 13.322 mGal.

Every kept hour is continuous ~1.86 Hz streaming. 3,502 of the 3,805 hours have
no timestamp gap over 5 s. The other 303 have 1-19 outage gaps between
streaming segments, and those segments average at least ~145 rows (~78 s).

## Conversion

1. `download.sh` checks the item metadata (id, title, DOI, and the pinned
   names, sizes, MD5s and disk paths). It fetches each file whole, because
   ScienceBase ignores Range, and restarts an interrupted transfer from byte
   0. It then checks size and MD5, the unit text in the data dictionary, ZIP
   CRCs and the member layout `HOVL_<year>/<doy>/HOVL<yyyymmddhh>.csv`, and
   records sha256 values in `download_status.tsv`. HOVL_2015.zip also holds
   a non-data helper, `HOVL_2015/temp` (6,458 bytes of `cd <doy>` /
   `clean_grav.csh` lines); it is accepted by exact name, size and content
   signature and ignored, and any other unexpected member is fatal.
2. `build.sh` (`scripts/build_samples.py`) walks the hourly members in sorted
   name order.
   - A row is kept only if it has exactly 6 comma fields, field 1 is a single
     timestamp, and field 2 has the form ` *-?d+.ddd`. Timestamps are
     `MM/DD/YYYY hh:mm:ss.sss` in 2015-2016 and `MM-DD-YY hh:mm:ss.ffffff` in
     2018. In January 2018 (doy 015-017, 415,146 rows) the logger wrote no
     comma between timestamp and gravity (5 fields); those rows are split
     into the same 6 fields. Bytes are decoded latin-1 and matched with
     ASCII-only patterns, so the rare glitch line with non-ASCII bytes is
     dropped.
   - Datalogger line splits and truncations are dropped and counted. These are
     lines with 1-5 fields: 0.45% of lines in 2015, 0.10% in 2016, none in
     2018. Also dropped are 6-field remnants whose timestamp was lost in a
     split (387 in 2015, 9 in 2016).
   - Three hour rules are applied in this order, and the first one that
     matches is recorded as the reason in `excluded_hours.jsonl`:
     1. **short**: fewer than 1,000 valid rows.
     2. **fragmented**: 20 or more forward gaps over 5.0 s between the
        timestamps of consecutive valid rows. Timestamps are converted to
        absolute datetimes, so the 23:59:5x -> 00:00 crossing at the start of
        hour-00 files is not a gap. Backward steps are ignored.
     3. **fill**: one value covers 80% or more of the rows (flatline check,
        relevant to the 2018 collapse).
   - The fragmented rule removes a regime that the release does not describe.
     Its data dictionary speaks only of ~2 Hz streaming, but from 2015-02-12
     to 2015-03-26 the logger was duty-cycled. It wrote bursts of ~17 readings
     at 0.537 s, then went silent for ~47 s (45.8-48.9 s at p1-p99), 60-64
     bursts per hour, about 1,085 rows per hour. That is just above the
     short-hour threshold, so the earlier rules let these hours through. The
     rule also catches 10 fragmented hours in May/June 2015 and the
     failing-logger hours of 2016-01-14..16 (84-277 gaps per hour, typically
     8-15 s). Excluded hours:
     - 2015: 13 short and 1,060 fragmented (408 in February, 642 in March,
       10 in May/June). Twenty-two of the fragmented hours are also flat at
       +50.000 mGal, the Aliod range limit; earlier builds listed them as fill.
     - 2016: 29 fragmented.
     - 2018: 1 fill (flat at -50.000 mGal).
   - Small out-of-order row runs at datalogger line splits (1,628 backward
     timestamp steps in 427 kept hours, no repeated timestamps) are kept in
     published file order. Time is not an emitted axis.
   - Range-limit readings inside otherwise live hours are kept as published:
     3 kept hours contain 3,360 values of exactly -50.000 mGal (0.013%).
   - Each kept value is `float(field 2) + 0.0` packed as `<d`. The `+ 0.0`
     turns the 16,080 `-0.000` tokens in kept 2015 rows
     (`kept_negative_zero_tokens_stored_as_plus_zero` in ingest_stats.json) into +0.0 rather than
     IEEE negative zero; the sign of a zero reading carries no information.
   - Outputs: `samples/<id>/hovl_g721_aliod_raw_gravity_mgal_f64/HOVL<yyyymmddhh>.bin`,
     `index/<id>/samples.jsonl`, `filtered/<id>/ingest_stats.json` (per-year
     drop counts) and `filtered/<id>/excluded_hours.jsonl`.
3. `verify.sh` (`scripts/verify_samples.py`) re-derives every hour on its own
   and applies the same row policy and the same three hour rules in the same
   order. It uses a byte-level regex reader, `strptime`-parsed timestamps for
   the gap count, and integer microGal arithmetic (`micro / 1000`, correctly rounded, the
   same as `float()` of the text). It compares the sample bytes, index fields
   (including the per-hour gap count),
   exclusion counts, checksums, duplicate samples, floors and manifest totals.

Aliod resets, steps, tides and drift are kept exactly as published. The
timestamps and columns 3-6 (long and cross level counts, meter temperature,
battery voltage) are not emitted.

## Width note

The source is decimal text with no binary width. The 3-decimal milligal values
are stored as the IEEE binary64 result of `float()`. This follows the accepted
decimal-lattice recipes `wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64` and
`github_openkbp_hn_imrt_dose_gy_f64`. To be clear, the values also fit an
int32 microGal count, and their 4-5 significant digits would round-trip
through float32. The f64 representation is the faithful parse, not a
precision requirement. The kept 2016 hours have only 686 distinct values (from
-6.672 to 4.343 mGal), so this is a low-cardinality float64 stream.

## Self-test

The parsers were first run on the real HOVL_2016.zip plus synthetic 2015/2018
zips containing short hours, fill hours and split lines. After the driver
downloaded the real 2015 and 2018 zips, the 2018 timestamp change, the
January 2018 5-field variant, the 2015 stray member and a non-ASCII glitch
line were found and handled as described above. Build and verify agree,
and verify rejects a sample with one byte flipped.
