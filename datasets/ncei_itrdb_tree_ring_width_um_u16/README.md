# NOAA NCEI ITRDB raw total ring widths, 0.001-mm files, uint16

Raw annual tree-ring widths from the International Tree-Ring Data Bank
(ITRDB), archived by NOAA NCEI / World Data Service for Paleoclimatology.
Each primary sample is one ITRDB site measurement file (`<site>.rwl`): all
measured cores/radii of one site, as published in one ITRDB study with its own
NCEI landing page and DOI. Values are native integer micrometres, stored as
little-endian `uint16`.

## Source and license

- Archive: <https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/>
  (regional subdirectories; readme `readme_measurements.txt`).
- License, per study (pinned in `sources.tsv` column `data_license_url`,
  copied into every index row with `license_spdx` and `license_basis`):
  - NCEI paleo-search exposes a per-study `dataLicenseUrl`. Of the 1,894 kept
    files, 18 come from studies that declare CC0 1.0
    (`https://creativecommons.org/publicdomain/zero/1.0/`) and 22 from studies
    that declare CC BY 4.0 (`https://creativecommons.org/licenses/by/4.0/`).
    No pinned study declares any other license; a file whose study did would
    be excluded (`license_other`, 0 files).
  - The other 1,854 kept files belong to legacy studies that declare no
    license (`license_basis = legacy_study_no_declaration`). For those, NCEI's
    ISO metadata (e.g. `noaa-tree-8602.xml` for AK091) lists accessConstraints
    "None", liability disclaimers and a citation request only. The
    catalog.data.gov records harvested from NCEI for ITRDB studies (checked:
    AK078, AK091, both legacy studies) declare CC0 1.0. This is evidence for
    legacy studies in general, not a per-study declaration for each.
  - NCEI's ITRDB contribution guide
    (`https://www.ncei.noaa.gov/pub/data/paleo/templates/contributing-itrdb.pdf`)
    says: "If the dataset has been produced by a U.S. Federal Agency, Creative
    Commons CC0 should be selected. Otherwise, select either Creative Commons
    CC0 (preferred) or CC BY 4.0." This applies to current contributions;
    legacy studies predate the per-study license field.
  - The manifest therefore declares `CC0-1.0 OR CC-BY-4.0`. Attribution for
    the CC BY 4.0 studies (and the citation NCEI asks for on all of them) is
    carried per sample: `source_url`, `study_code` and `data_license_url` are
    in each index row.
- Citation: the readme says "PLEASE CITE ORIGINAL CONTRIBUTOR WHEN USING THIS
  DATA". Cite each study as NCEI requests, e.g. *Wiles, G.; Wilson, R.J.S.;
  D'Arrigo, R.D. (2010-02-10): NOAA/WDS Paleoclimatology - Wiles - Rock Tor -
  TSME - ITRDB AK091. NOAA NCEI. https://doi.org/10.25921/wmh0-jd27*. Each
  sample's study code is its file stem; the NCEI paleo-search API
  (`/access/paleo-search/study/search.json?searchText=<code>`) resolves it to
  the investigators and DOI.

## Scope

`discover.sh` parsed the directory listings of every regional measurement
directory on 2026-11-30: africa, asia, atlantic, australia, centralamerica,
europe, southamerica, northamerica/canada, northamerica/mexico and
northamerica/usa. It pinned 6,635 plain total-ring-width files (names matching
`^[a-z]+[0-9]+\.rwl$`), 404,169,894 bytes, with exact sizes, into
`sources.tsv`. Excluded by name: earlywood/latewood (`e`, `l`), density
(`n`, `x`, `i`, `t`), other suffix variants (`w`, `p`, `b`, `d`, `c`, `h`,
...), and the `-noaa.rwl`/`-noaa.txt` template files. Special collections
outside the regional tree (`miramont2025`, `schoenauer2025`, `vothrurup2026`,
`zhao2018`, `supplemental`) are not included.
One listed name, `northamerica/usa/ut528.rwl` (376 bytes), is a withdrawn-data
notice: a Tucson header plus "will be re-posted ... upon completion of
research", with no measurements. It is excluded explicitly in
`scripts/parse_listing.py` (`PLACEHOLDERS`), because the download validator
rejects it on every pass.

`discover.sh` then walked the NCEI paleo-search study metadata (79 bulk
pages of `search.json?dataPublisher=NOAA&dataTypeId=18&searchText=ITRDB`,
then one per-study query per still-unmatched file stem) and pinned three more
columns per row: `study_code`, `data_license_url` and `declared_variable`.
`declared_variable` is the non-age `cvWhat` of the exact `dataFile`, matched on
the URL path after `/treering/measurements/` (`<region>/<file>`), not on host.
When several studies list a file (3 rows: a streamflow reconstruction study
links mt110, mt114 and wy027 without variables), the owning ITRDB study
(`studyCode` equal to the file stem) wins. Of the 6,635 rows, 6,574 declare
`physical property>width>total ring width`, 3 declare
`physical property>density>latewood density` (cana650, cana651, cana652),
11 declare no variable (`<none_declared>`) and 47 are listed by no study
(`<no_metadata>`).

Precision is known only after download. Realized build (2026-11-30) over the
6,635 pinned files, in the order the checks are applied:

| status | files |
|---|---|
| `parse_reject` (format defects, any precision) | 883 |
| `precision_cmm` (all markers 999, 0.01 mm) | 3,738 |
| `precision_mixed` (both markers) | 65 |
| `no_metadata` (no paleo-search study lists the file) | 9 |
| `declared_not_trw` (declared variable is not total ring width) | 10 |
| `license_other` (study license not CC0 1.0 / CC BY 4.0) | 0 |
| `suspect_scale` (median < 100 µm) | 6 |
| `suspect_quantity` (median series CV < 0.20) | 3 |
| `duplicate` (identical payload already kept) | 6 |
| `near_duplicate` (subset/update of a larger kept file) | 21 |
| **kept** | **1,894** |

There were 1,949 files with only -9999 markers that parse strictly. Only 9
of them (0.46%) are unmatched (`no_metadata`). Eight of the nine are
byte-identical in data to a kept file filed in another directory:
`usa/gtm003`, `usa/gtm004` (same as `centralamerica/gtm003`, `gtm004`), and
`co585`, `co642`, `co643`, `co645`, `id044`, `id045` (same as `wy031`,
`wy042`, `wy043`, `wy045`, `wy079`, `wy080`). Only `mexi026` is lost to the
metadata rule. `declared_not_trw` holds the three latewood-density files and
seven files with no declared variable (ca730-ca735, id037).

Of the 883 parse rejects, 349 had only -9999 markers. The reasons were
negative placeholders inside a series (165, mostly -8, -8888, -7, -5, -888),
year discontinuities (113, e.g. short first decade lines) and trailing text
or shifted columns (69, e.g. `GAP` annotations in kyrg008). These files are
logged, not repaired.

Kept files by region: usa 921, canada 362, asia 224, europe 194, mexico 82,
southamerica 72, australia 29, africa 6, centralamerica 4.
Primary output: 1,894 samples, 16,171,698 values, 32,343,396 bytes. The
smallest sample has 76 values, the median 5,437 and the largest 442,586.
The layout auxiliary holds 166,656 int32 values (83,328 series; 1 to 649 per
file, median 33).

## Homogeneity rules

Mixing scales is the main trap. A Tucson series ends with `-9999` when values
are in 0.001 mm, or with `999` when they are in 0.01 mm.

- A file is kept only if **every** series ends with `-9999`. Any `999` marker,
  including mixed files such as `ia044`, rejects the file.
- The file's declared variable (NCEI study metadata, exact `dataFile`)
  must be exactly `physical property>width>total ring width`. The name filter
  alone is not enough: cana650/651/652.rwl are plain names but declared
  maximum latewood density.
- A file whose median is below 100 µm is excluded as a likely mislabeled
  0.01-mm file (logged as `suspect_scale`).
- Quantity plausibility: a file is excluded (`suspect_quantity`) when the
  median, over its series with at least 20 rings, of the per-series
  coefficient of variation (population stdev / mean) is below 0.20. Raw ring
  widths vary strongly from year to year (the lowest kept file is at 0.24);
  density and reflectance series do not. This catches upstream mislabels the
  metadata misses (all three are declared total ring width):
  - `or136.rwl` (CV 0.08): same data as `or136bl.rwl`, whose header code is
    BL (blue intensity).
  - `russ239.rwl` (CV 0.15): density-like values 560-940, while `russ239x`
    holds width-like values.
  - `russ210.rwl` (CV 0.12): values 4,400-8,600.
  verify.sh recomputes this CV from each stored sample and its layout.
- Exact duplicate payloads across directories are dropped (first kept, in
  `sources.tsv` order).
- Subset/update studies: after all other filters, candidates are taken in
  descending value count (ties in `sources.tsv` order). A file is marked
  `near_duplicate` when at least 80% of its series with at least 20 rings have
  an exact value sequence (ignoring id and start year) already present in a
  retained file. Examples: cana354 (in cana600), mt127 (in mt153), co651
  (in co652), japa010 (in japa011), cana224 (in can677), ak199 (in ak100),
  co600 (in co692), mt120 (in mt178), cana643 (in can679), mo048, mo049 and
  mo076 (in mo077), mexi022 (in mexi023). Output order stays `sources.tsv`
  order. verify.sh re-applies the rule to the stored kept samples.
- verify.sh requires at least 60% of all values to exceed 255 (realized
  80.6%), so the uint16 width is not hollow.
- Resolution subset: all kept files are in µm with -9999 markers, but some
  were measured more coarsely. In 135 kept files every value is a multiple
  of 10 (0.01-mm resolution recorded in µm), in 14 a multiple of 5 (not 10),
  and in 101 a multiple of 2 (not 10); 1,644 have 1-µm resolution. They share
  unit and magnitude, and are kept native.

## Parsing (scripts/tucson.py)

Fixed-width Tucson decadal format: id in columns 1-8, year in columns 9-12
(8-12 for negative years), then up to ten 6-character integer fields. Header
lines (3-line `RT`-style headers, `####` comment headers, `#` lines) are
accepted only before the first data line. The file is rejected and logged in
`filtered/<id>/file_status.jsonl`, never guessed at, when it has:

- an unparseable line after the data starts (trailing text, shifted columns),
- a year discontinuity inside a series (duplicated or missing decade lines,
  split series with a repeated id),
- a series without an end marker,
- a negative placeholder (`-999`, `-1`, ...) or a value above 65535.

Zero widths (locally absent rings) are genuine and kept.

`build.sh` emits:

- `itrdb_ring_width_um_u16` (primary): the series of one file, end markers
  removed, concatenated in file order. One sample per site file.
- `itrdb_series_layout_i32` (auxiliary): int32 pairs `(start_year,
  ring_count)` per series, so the series boundaries can be recovered. Series
  ids are in `file_status.jsonl`.

`verify.sh` re-classifies every source file and re-derives each sample
byte-for-byte. It re-checks the declared variable, the license and the
index license/study fields of every kept file, recomputes the median series
CV and re-applies the near-duplicate rule from the stored samples. A second, regex-token decoder cross-checks the stored values.
It also checks index fields (sizes, SHA-256, source SHA-256, min/max), layout
sums, non-constancy, at least 16 distinct values per sample, the global
fraction above 255, and the manifest totals.

Self-tests on synthetic Tucson files covered: header plus four series,
including an 8-character id, a 7-character id with a negative start year,
values 999/0/65535 inside a µm series, and `\r\r\n` line ends with a DOS EOF
byte. Rejection was confirmed for duplicated decade lines, negative
placeholders, missing markers, shifted columns, mid-file comment lines, split
series and uint16 overflow. A one-byte tamper of a built sample makes verify
fail.

## Natural record argument

Individual series are 100-500 rings, below the 1,000-value median floor. The
ITRDB publication unit is the site measurement file: one study, one landing
page, one DOI, one `.rwl`, like a station file in a climate archive. Samples
are never concatenated across sites. Per-series boundaries are kept as
auxiliary metadata.

## Download

`download.sh` checks that `sources.tsv` matches the pinned count and bytes and
does a one-byte liveness GET. It then fetches pending files in batches of 100
through `curl --config` (connection reuse, `--retry 5 --retry-all-errors`,
stall detection), pausing 2 s between batches, for up to 5 passes. A file is
promoted only if curl reported exit 0 and HTTP 200 and the payload is text
(no NUL, not HTML) containing a Tucson data line. LF, CRLF and bare-CR line
endings are all accepted: 86 pinned files, mostly from the Schweingruber
collection, use old-Mac bare CR, and the parser normalises all three. Files already present at
their pinned size are skipped, so re-runs resume. NCEI publishes no checksums.
When a file was revised upstream after the pin (curl succeeded but the size
differs), it is recorded in `size_drift.tsv`; more than `MAX_DRIFT` (25) such
files fails the run. SHA-256 of every file goes to
`downloads/<id>/download_manifest.tsv`. Expected time is about 1 hour.

## Files

- `discover.sh`, `scripts/parse_listing.py`, `scripts/pin_metadata.py`:
  re-resolve `sources.tsv` (listings, then study metadata columns).
- `download.sh`, `scripts/dl_helper.py`: fetch and validate.
- `build.sh`, `verify.sh`, `scripts/itrdb_build.py`, `scripts/tucson.py`.
