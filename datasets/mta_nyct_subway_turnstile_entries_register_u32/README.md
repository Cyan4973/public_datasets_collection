# MTA NYCT subway turnstile ENTRIES register (data.ny.gov, 2014-2022), uint32

One little-endian `uint32` sample per Saturday-to-Friday MTA weekly turnstile
report. Each sample holds the raw cumulative **ENTRIES** register reading of
every turnstile (SCP) at every audit event of that week, in the original MTA
file order: `c_a, unit, scp, date, time, description`. Within a device the
values climb in small steps. Between devices they jump to an unrelated
register level anywhere in 0..2^31. Values are stored exactly as published,
with no de-cumulation, delta coding or deduplication.

- Source: nine retired, static Socrata views "MTA Subway Turnstile Usage
  Data: YYYY" on data.ny.gov (2014 `i55r-43gk` ... 2022 `k7j9-jnct`; see
  `manifest.toml` for ids and date spans). The views split by audit date and
  do not overlap. The 2014-2017 per-division duplicate views are not used.
- Rights: OPEN-NY Terms of Use (see "Rights caveat" below).
- Scope: 107 weeks, the first usable week of each month from 2014-02 to
  2022-12. Expected output is 21,889,647 values (87,558,588 bytes). Samples
  hold 189,182-291,188 values each (median 201,118).
- Primary series: `entries_u32`. EXITS is deliberately not emitted, because
  it is the same kind of register and would be a sibling clone. Station,
  SCP and time are not emitted either.

## Week selection (`discover.sh` → `weeks.tsv`)

For each month, walk its Saturdays in order and take the first Saturday S
that passes all three checks:

1. Dates S..S+6 all fall inside one yearly view.
2. All 7 of those dates have rows. The portal is missing whole weekly
   files, for example 2017-02-04..10.
3. No `(c_a, unit, scp, date, time, description)` key appears more than
   once. Three weeks were loaded into the portal twice: 2015-01-03,
   2020-08-01/15/22 and 2020-10-03.

Of the 107 months, 94 use their first Saturday and 13 fall back to a later
one (`skipped_saturdays` column; every decision is in
`discover_decisions.tsv`). January 2014 has no data, because the 2014 view
starts on 2014-02-01.

`weeks.tsv` pins five server aggregates for each week, all computed with the
same `$where` as the data pages: `count(*)`, `count(entries)`, `min`, `max`
and `sum(entries)`.

## Download (`download.sh`)

The script uses curl only, with `--get --data-urlencode` and retries. For
each week it:

1. Checks the server aggregates against the pins, then runs the
   duplicate-key query, which must return `[]`.
2. Pages `$select=entries` with
   `$order=c_a,unit,scp,date,time,description,:id` (the 2014 view uses
   `` `desc` ``), `$limit=50000` and `$offset`. Adding the full key plus
   `:id` makes the order total, so offset paging cannot repeat or drop rows.
3. Validates every page: the header is exactly `"entries"`, and each row is
   one quoted unsigned integer below 2^32. Paging stops at the first short
   page.
4. Requires the concatenated pages to reproduce the pinned rows, min, max
   and sum exactly. A week that does not match is refetched up to 3 times,
   after which the run fails.

Page sizes and sha256 values go into `<week>/week_summary.json`. The script
also re-checks the metadata of all 9 views (name, attribution, pinned
`rowsUpdatedAt`, column types, no restrictive license field) and the
permissive sentences in the OPEN-NY Terms of Use PDF.

Expected on disk: about 190 MB of CSV across about 440 pages, transferred
gzip-compressed.

## Build and verify

- `build.sh` parses the pages with `csv.reader` and calls `int()` on each
  value. It range-checks 0 <= v < 2^32, writes `array('I')` in little-endian
  order, and writes the index plus `filtered/<id>/ingest_stats.json`. The
  stats file records the shares of values >= 2^16 and >= 2^24, the share of
  small forward deltas, and the mode share.
- `verify.sh` re-parses the pages with an independent byte-level regex
  parser and re-checks the page sha256 values. It then compares the sample
  bytes and the pinned aggregates, re-runs the degeneracy checks (at least
  100,000 values, at least 10,000 distinct values, no single value filling
  25% or more, no byte-identical samples), and checks the index fields and
  the manifest totals.
- Missing values: none exist (`count(entries) == count(*)` in every pinned
  week). Any empty, non-integer, signed or out-of-range cell is fatal.

## Rights caveat

There is no CC/SPDX license. The views carry `licenseId = null` and the
attribution "Metropolitan Transportation Authority". Rights rest on the
OPEN-NY Terms of Use. The quoted sentences say users may "use our government
information however you wish" with no attribution, share-alike or
pre-approval requirements.

The same document's website-conduct section forbids accessing the site
"through unauthorized means, including ... by using an automated device,
script, bot". This recipe uses only the portal's documented public SODA API,
anonymously, with sequential requests.

## Known characteristics

- Some registers are stuck, for example `117440512 = 0x07000000` repeated.
  Others reset or sit at 0. All are kept.
- 2014-02..05 weeks have about 290k rows, against 190-215k later. The extra
  rows come from two staggered 4-hourly audit schedules
  (03/07/11/15/19/23h and 00/04/08/12/16/20h), not from duplication.
- 2020-2021 weeks keep the same quantity and lattice; only the step sizes
  between readings shrink, because ridership fell.
- Devices from PATH (PTH), Staten Island Railway (SRT) and Roosevelt Island
  Tram (RIT) appear in the same MTA audit files and are kept. They are the
  same register type from the same reporting system, and about 7% of rows.
