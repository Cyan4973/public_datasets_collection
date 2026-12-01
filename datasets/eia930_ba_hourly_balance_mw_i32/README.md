# EIA-930 balancing-authority hourly demand and net generation (int32)

Raw reported hourly operating values of U.S. balancing authorities (BAs) from
the U.S. Energy Information Administration's Hourly Electric Grid Monitor
(Form EIA-930), in integer megawatts, stored as little-endian int32.

- Source: <https://www.eia.gov/electricity/gridmonitor/>, six-month bulk files
  `sixMonthFiles/EIA930_BALANCE_<YYYY>_<Jan_Jun|Jul_Dec>.csv`
- Scope: all 22 complete half-years, `2015_Jul_Dec` (EIA-930 started in July
  2015; `2015_Jan_Jun` is an HTML soft-404) through `2026_Jan_Jun`.
  `2026_Jul_Dec` was still being filled on 2026-11-30 and is excluded. The URL
  list is `sources.tsv`.
- License: public domain, U.S. Government work. From
  <https://www.eia.gov/about/copyrights_reuse.php>: "U.S. government publications
  are in the public domain and are not subject to copyright protection. You may
  use and/or distribute any of our data, files, databases, reports, graphs,
  charts, and other information products that are on our website". EIA asks
  for an acknowledgment with the publication date.

## Series

| series | source column | meaning |
|---|---|---|
| `eia930_ba_demand_mw_i32` | `Demand (MW)` | BA hourly demand |
| `eia930_ba_net_generation_mw_i32` | `Net Generation (MW)` | net generation inside the BA |

One sample is one BA in one six-month file for one quantity, at about 4,344 to
4,416 hourly values in ascending UTC hour order, written to
`samples/<id>/<series>/<BA>_<period>.bin`. Only the raw reported columns are
used: the `(Imputed)` and `(Adjusted)` variants, the demand forecast, and all
generation-by-fuel columns are left out. `Total Interchange (MW)` is also left
out (see "Why Total Interchange is excluded" below); `download.sh` still checks
for it as a header sanity column.

The first nine columns have the same names in every file from 2015 to 2026.
Only the fuel-mix columns changed: 2015–2018 H1 files have 19 columns and the
2025+ files about 70. The scripts select columns by header name.

## Missing values and degeneracy (same policy in build and verify)

- Rows are keyed by (BA, `UTC Time at End of Hour`). A row is malformed and
  skipped if its BA is empty or its UTC time can't be parsed or isn't on an
  exact hour. If a BA repeats a UTC hour within a file, the first row in file
  order is kept.
- After stripping thousands separators, a cell must be an integer literal (a
  `.0` fraction is accepted) with magnitude at most 300,000 MW. Anything else
  is missing. The bound is physical: the largest BA, PJM, peaks near 165 GW.
  The raw columns contain 277 cells above it across the 22 files. These are
  telemetry sentinels or overflow glitches, for example `2147480000` (PJM
  2021 H2), `4294975xx`-style values (SEC net generation 2015–2016) and
  `-99913444` (TVA 2017 H2). They count as missing; the index records
  `implausible_cells` per sample. Smaller per-BA spikes below the bound are
  kept as reported.
- For each BA-half-quantity:
  - Leading and trailing missing hours are trimmed. This handles BAs that start
    or retire mid-half.
  - The record is kept only if all of these hold:
    - it has at least 1,000 values
    - missing hours within the span are at most 5%
    - no single value covers more than 50% of the values (this drops non-reporting
      or generation-only BAs with constant zero demand)
    - it has at least 32 distinct values
    - no run of identical consecutive values is longer than 168 h
- Missing hours inside a kept record are dropped, not imputed. Each index row
  records `missing_hours`, the span and the first and last UTC hour.
- Drop counts by reason are in `filtered/<id>/build_summary.json`.

`verify.sh` re-parses every CSV with a separate parser (`csv.DictReader`,
`strptime`, `Decimal`). It re-applies the policy, byte-compares every sample,
checks every index field, checks for stray files and the manifest counts,
re-checks degeneracy on the stored bytes, and checks that all sample payloads
are pairwise distinct by sha256 (no byte-identical samples anywhere in the
recipe).

## Download

`download.sh` fetches whole files with curl, because eia.gov ignores Range
requests, so there is no `-C -` resume. Before each file it checks liveness with
HEAD and rejects a `text/html` content type (the soft-404). EIA reissues these
files with revised data, so sizes and checksums are not pinned. Each file is
validated semantically instead:

- required header columns
- 100k to 1.5M rows, 30 to 150 BAs
- `Data Date` within the declared months (at most 1% outliers)
- at least 50% integer demand cells

The observed bytes, md5 and Last-Modified go into
`logs/<id>/observed_sources.tsv`. The total download is about 0.89 GB.

## Caveats

- Magnitude varies by BA, from about 100 MW to about 160,000 MW, on one
  lattice: integer MW, hourly. Most samples fit in int16. Only six BAs
  genuinely exceed 32,767 MW in demand and net generation: PJM, MISO, ERCO,
  SWPP, SOCO and CISO (about 15% of those samples). After the 300,000 MW
  bound, no value uses the upper int32 byte, and the largest stored magnitude
  is 262,651. Another ~20 smaller BAs pass 32,767 only through isolated raw
  spikes that stay below the bound and are kept as reported. Examples: AVA
  2025 H2 peaks at 191,180 against a normal ~1–2 GW, FMPP reaches about 50–90 k,
  SCL 2025 H1 drops to -54,511, and PJM 2020 reaches 215–263 k. In total 380
  of the 2,457 samples exceed the int16 range (genuine large BAs plus spike
  samples). The int32 width is the natural container for the source's range,
  but the realized material mostly uses the low two to three bytes.
- These are raw operator reports, with spikes, occasional negative demand and
  gaps. They are kept as reported when they pass the policy above.
- The BA set changes over time as BAs merge, retire or are added. Realized:
  69 distinct BAs, with 56 in demand and 67 in net generation. There are
  2,457 samples (1,154 demand / 1,303 net generation), 10,705,711 values,
  42,822,844 bytes, median 4,367 values per sample. Generation-only BAs have no
  demand column, which accounts for the 210 empty demand records.

## Why Total Interchange is excluded

`Total Interchange (MW)` was emitted in an earlier draft and removed after
review, for three measured reasons:

- Duplication: for generation-only BAs (AVRN, DEAA, GRID, GRIF, GRMA, GWA,
  HGMA, WWA) demand is empty and TI equals NG. 92 BA-halves were
  byte-identical to the same BA-half's net generation sample, and 41 more were
  equal on 60–99.9% of hours.
- Hollow width: only 57 of 5,815,658 TI values left the int16 range, all of
  them operator spikes, so as int32 it is hollow.
- Redundancy: across 725 hour-aligned D/NG/TI triples, `NG - D == TI` exactly
  on a median 99.9% of hours, so TI repeats information already carried by the
  two kept series.

Demand and net generation never coincide byte-for-byte (at most about 26% of
hours are equal, on TAL); `verify.sh` enforces that no two samples share a
sha256.
