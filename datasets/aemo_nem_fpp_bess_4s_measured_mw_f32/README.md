# AEMO NEM FPP 4-second measured MW of grid-scale batteries (float32)

4-second SCADA active-power traces of every registered grid-scale battery
energy storage system (BESS) in Australia's National Electricity Market (NEM).
They come from AEMO's Frequency Performance Payments (FPP) next-day `UNIT_MW`
reports, column `MEASURED_MW` ("Measured MW (4 second SCADA measurement in
MW)"). Values are signed: negative means charging. Each battery's trace mixes
held SCADA runs, exact zeros while idle, sign flips, and bursts of
regulation-FCAS response.

## Scope

- **Span:** 19 consecutive NEM trading days, 2026-11-14 .. 2026-12-02. Both
  half-day reports are used:
  - `h1` = `PUBLIC_NEXT_DAY_FPPMW`, 04:00:04 .. 16:00:00 NEM time (UTC+10);
  - `h2` = `PUBLIC_NEXT_DAY_FPPMW_2`, 16:00:04 .. 04:00:00 the next day.
  - A report file dated D covers trading day D-1, so the file dates are
    2026-11-15 .. 2026-12-03, giving 38 report files (36 realized, see
    below).
- **Sample:** one sample per report file, the BESS block of that file. Every
  surviving battery trace is 10,800 consecutive 4 s values, and the traces
  are concatenated in sorted-DUID order. Each file is the natural record AEMO
  publishes. In the source, rows are interleaved by timestamp across ~488
  units; the build de-interleaves them so that each DUID's trace is
  contiguous. The kept DUIDs and their order are listed in `units` in
  `samples.jsonl`.
- **Units:** the BESS DUID list (`scripts/bess_duids.txt`, 72 DUIDs) is pinned
  from AEMO's own registration data, MMSDM 2026-11 tables. A DUID qualifies
  when both conditions hold:
  - every DUDETAILSUMMARY row overlapping the window has
    `DISPATCHTYPE = BIDIRECTIONAL`;
  - every genset it maps to through DUALLOC has
    `GENUNITS.CO2E_ENERGY_SOURCE = 'Battery Storage'`.

  The following are excluded:
  - the hybrid MVSES1, whose gensets are Battery Storage + Solar;
  - battery components registered as plain GENERATOR (GSWF1B1, QPSFB1,
    LOYYB1, TALWB1), which are one-sided;
  - all wind, solar, thermal, hydro and load units.

  `download.sh` and `build.sh` both re-derive the list from the downloaded
  tables and fail on any difference. Units registered mid-window or missing
  from FPP (e.g. MOORABS1) simply yield no or partial traces, and partial
  traces are dropped.
- **Realized scope (build of 2026-12-16):** 36 samples, 1,914 unit traces,
  20,671,200 float32 values, 82,684,800 bytes. 69 of the 72 pinned DUIDs
  appear in every file and 68 contribute at least one trace. Each sample
  holds 16-65 traces (0.69-2.81 MB). Values range from -829.38 to
  +587.56 MW, and the largest per-sample exact-zero fraction is 8.8 %.
  - Both 2026-11-25 reports (h1 and h2) have a gap in the source: every unit
    lacks ~2,775 (h1) / ~2,925 (h2) of its 10,800 slots. Under the drop rule
    they yield no sample, so 36 of the 38 files are realized. This also
    explains why the 2026-11-26 members are smaller.
  - Drops across all 38 files: 431 traces had flag-0 values (427 of them
    with fewer than 1,000 bad slots, typically 2-450), 139 traces were idle
    or held (≥80 % one value) and 138 had missing slots (all on 2026-11-25).
    Flag-0 drops cluster in the h1 (daytime) reports of some days, e.g.
    52 of 69 units on 2026-11-26 h1.
  - About 10.3 % of the kept values carry flag 2 (suspect). They are kept as
    published.

## Download

The weekly ARCHIVE zips (`PUBLIC_NEXT_DAY_FPPMW[_2]_<date>.zip`, 0.5-0.6 GB
each) store seven deflated daily zips back to back. Each daily zip holds one
~690 MB CSV with all ~488 FPP units. `discover.sh` read each weekly zip's
central directory (a 64 KiB tail range GET) and pinned each needed member in
`scripts/members.tsv`: offset, range length, CRC32 and size of the daily zip.

`download.sh` range-fetches only those 38 members (2,966,211,722 bytes). It
requires HTTP 206 and resumes manually from the current `.part` length, with
`--speed-limit/--speed-time` and no `--max-time`. Each member is then fully
validated (`scripts/validate_member.py`):
- both deflate layers are stream-inflated and both CRC32s and sizes checked;
- the C header must name the expected report;
- the `I,FPP,UNIT_MW` header must carry the needed columns;
- sampled D rows must lie in the half-day window;
- the `C,"END OF REPORT",<n>` line count must match.

The three registration tables (~0.4 MB) are pinned by size and sha256.
CURRENT/FPPDAILY is not used because it rolls off after ~60 days. nemweb
publishes no checksums, so `download.sh` writes `SHA256SUMS`.

## Build (local only)

`scripts/build.py` stream-inflates each member (`scripts/fpp_stream.py`;
neither the CSV nor the daily zip is held in memory). It keys columns on the
`I,FPP,UNIT_MW` header and keeps `D,FPP,UNIT_MW` rows of pinned BESS DUIDs.
Each row goes into its 4 s slot. If a slot is duplicated, the highest
`VERSIONNO` wins (every row observed so far is version 1).

A (DUID, file) trace is **dropped whole** in any of these cases:
- any of the 10,800 slots is missing;
- a value is blank, non-numeric or non-finite;
- two equal-version duplicates conflict;
- any `MW_QUALITY_FLAG` is not 1 (good) or 2 (suspect). AEMO defines
  0 = bad and -1 = not used in the FPP calculation;
- one float32 value fills >= 80 % of the trace (idle or held all half-day).

No NaN or sentinel values ever enter the stream. Drop reasons per file are in
`filtered/<id>/ingest_stats.json`.

Suspect-quality values (flag 2) are kept as published and counted per sample
(`quality_suspect_count`). They mostly accompany held, unchanged SCADA
readings.

## Width honesty

`MEASURED_MW` is published as `NUMBER(18,8)` decimal text, but most values
are binary32 SCADA readings printed to 8 decimals (e.g. `7.06999969` =
float32(7.07)). In a 7,456-value probe of BESS rows, 64.5 % of the texts
round-trip exactly through float32. The rest carry more significant digits
than binary32 holds, and they lose their last digit(s). The worst relative
error is 5.8e-8, i.e. half an ulp.

Conversion is `float(text)`, then `struct.pack('<f')`, which rounds to
nearest. Index `min`/`max` are computed from the stored float32 values.

## Verify

`scripts/verify.py` uses an independent decode path:
- zlib inflates the outer member into a temporary daily zip;
- `zipfile` opens the CSV, `csv.reader` parses it, `datetime` assigns slots;
- `array('f')` packs the values.

It applies the same drop policy and byte-compares every sample. It then
checks:
- the index fields, including min/max and sha256;
- that values are finite and |MW| <= 2000;
- that no single value fills >= 80 % of a sample;
- that each sample has >= 100 distinct values;
- that DUIDs are a subset of the pinned list;
- that the manifest totals match.

## License

AEMO Copyright Permissions: "AEMO confirms its general permission for anyone
to use AEMO Material for any purpose, but only with accurate and appropriate
attribution of the relevant AEMO Material and AEMO as its author."
(https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions;
the same evidence was accepted for `aemo_nem_dispatch_regional_rrp_f64`.)
Attribute AEMO as the author of the FPP UNIT_MW data.

## Novelty

This is a new quantity: per-unit 4 s SCADA active power of grid-scale
batteries. The only same-host recipe is `aemo_nem_dispatch_regional_rrp_f64`,
which holds 5-minute regional prices from a different MMSDM table, in f64.
No local, registry, ledger or downstream entry matches FPP/FPPMW/BESS.
