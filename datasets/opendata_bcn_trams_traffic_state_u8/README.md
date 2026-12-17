# opendata_bcn_trams_traffic_state_u8

Barcelona road-section traffic state codes (`estatActual`) from the Open Data
BCN dataset **"Informació de l'estat del trànsit per trams de la ciutat de
Barcelona"** (`trams`), calendar 2025, one uint8 timeline per
(section, month).

## Source

- Portal: https://opendata-ajuntament.barcelona.cat/data/en/dataset/trams
  (CKAN `package_show?id=trams`).
- License: CC BY 4.0. The package declares `license_id = CC-BY-4.0` and
  `license_title = "Creative Commons Attribution 4.0"`. Attribute Ajuntament
  de Barcelona / Open Data BCN.
- Resources: the 12 monthly CSVs `2025_MM_<Mes>_TRAMS_TRAMS.csv`
  (535,209,084 bytes in total). Their CKAN resource ids, sizes and server
  Last-Modified dates are pinned in `sources.tsv`, which `discover.sh`
  generates from metadata only (package_show plus one HEAD per file). Each
  CKAN `/download` URL 302-redirects to
  `https://opendata-ajuntament.barcelona.cat/resources/auto/transit/<file>`.
  CKAN publishes no checksum, so `download.sh` checks the size, the header,
  LF termination and in-month first/last timestamps, then records SHA-256 in
  `download_plan.tsv`.

## Material

Each CSV row is `idTram,data,estatActual,estatPrevist`, for example
`11,20250101001143,1,2`. Every snapshot of the traffic management centre
(5, 10 or 15 minutes apart) publishes one row per section, for about 532
sections with native ids 1..539. `estatActual` is an ordinal code:

| code | meaning |
|---|---|
| 0 | no data (sense dades) |
| 1 | very fluid |
| 2 | fluid |
| 3 | dense |
| 4 | very dense |
| 5 | congested |
| 6 | closed |

`estatPrevist` is the 15-minute forecast state. In a probe it equalled
`estatActual` in about 83% of rows, so it is a sibling clone. It is validated
(0..6) but not emitted.

## Output

- `samples/<id>/estat_actual_u8/<YYYY_MM>/tram_<idTram:04d>.bin` holds the raw
  uint8 codes of one section-month, in snapshot order: 2,900 to 4,260
  values per sample (median 3,755).
- `index/<id>/samples.jsonl` has the standard fields plus `month`, `id_tram`,
  `first_data`, `last_data`, `duplicate_timestamps`, `zero_share`, `min`,
  `max` and `sha256`.
- `filtered/<id>/ingest_stats.json` gives per-month row counts, sections
  seen, retained and dropped counts by reason, `[dropped_idTram,
  representative_idTram]` pairs for the duplicate and near-duplicate rules,
  late snapshot block counts (with timestamp and row count of each block),
  out-of-order and duplicate-timestamp counts, and code histograms.

## Policies

- **Ordering**: rows are grouped by `idTram` and stably sorted by `data`.
  The files are mostly time-ordered, but a few whole 532-row snapshot blocks
  per month are published after a later snapshot. The build counts them per
  month (`late_snapshot_blocks`): 4, 1, 5, 1, 13, 17, 7, 11, 3, 5, 6 and 4 for
  January to December, 77 of 44,130 blocks. Because each late block holds every
  section, `ingest_stats.json` flags every section as out of order. The stable sort
  puts those blocks back in time order. Duplicate timestamps are kept in
  published order and counted. There is no resampling and gaps are left as
  they are.
- **Missing values**: code 0 is the source's own no-data marker. It is kept
  natively inside retained timelines, and individual zeros are never imputed
  or dropped.
- **Retention rule** (per (month, idTram), idTram in ascending order within
  a month, rules applied in this order):
  1. `dropped_mostly_no_data`: code 0 makes up 80% or more of the values.
     These are sections with no live measurement.
  2. `dropped_short`: fewer than 1,000 values.
  3. `dropped_low_activity`: sort the counts of codes 1..6 in descending
     order. Drop if `sum(valid[1:]) / n < 0.01`. This removes single-code
     months, `{0,2}` day/night placeholder timelines (their switch times are
     shared across unrelated streets, e.g. 2025_01 sections 6/10/68/122/401),
     and months that are mostly closed (code 6).
  4. `dropped_duplicate`: the bytes equal those of a section already retained
     in the same month. The lowest idTram is kept. These are consecutive
     segments of one street that share one measurement, e.g. Ganduxer 57/58,
     Rosselló 254/255, Passeig de Sant Joan 192/194/196.
  5. `dropped_near_duplicate`: no more than 1% of positions differ from a
     section already retained in the same month. All sections share one
     length per month.

  Counts are reported in `ingest_stats.json` and in the manifest notes.
- **Fatal errors**: a header change, a wrong field count, a blank line, a
  non-numeric id or timestamp, or any code outside 0..6.

## Realized build (2025)

| quantity | value |
|---|---|
| rows read | 23,477,160 |
| section-months seen | 6,384 (532 sections x 12) |
| retained samples | 3,760 (293-337 per month) |
| dropped: code 0 share >= 80% | 1,757 |
| dropped: < 1,000 values | 0 |
| dropped: low activity (minority share < 1%) | 317 |
| dropped: exact same-month duplicate | 431 |
| dropped: near duplicate (<= 1% positions differ) | 119 |
| emitted values / bytes | 13,836,176 |
| retained code histogram 0..6 | 3,170,803 / 3,714,584 / 5,197,175 / 1,086,971 / 420,516 / 211,054 / 35,073 |
| duplicate (idTram, data) | 0 |
| late snapshot blocks | 77 of 44,130 |

Within a month every section has the same number of snapshots, from 2,900 in
April to 4,260 in December. The source has gaps, which are left as they are:
March ends on 03-31 at 21:10, April covers 04-01 08:35 to 04-30 15:45, and May
starts on 05-02 at 09:45.

Per-sample dominant-code share: the median is 0.473 and the 99th percentile
is 0.82. 48 samples (1.3%) have a single code at 80% or more. In 43 of them it
is code 1 or 2 (sections that are almost always fluid) and in 5 it is code 6
(closed most of the month, but with at least 1% other valid codes). In none of
them is it code 0. Every retained sample has at least two distinct codes in
1..6. Retained samples have a median code-0 share of 0.22 and a maximum of
0.79, mostly from night-time no-data runs.

## Scripts

- `download.sh` uses curl with resume (`-C -`) and a stall timeout (no
  `--max-time`) into `.part` files, then runs the semantic checks.
- `build.sh` / `scripts/trams_build.py` parses with a byte-level splitter.
- `verify.sh` / `scripts/trams_verify.py` is an independent csv-module
  re-derivation of all five retention rules. It compares the sample set, the
  bytes, every index field, the per-month drop counts and duplicate pairs in
  `ingest_stats.json`, and the manifest counts. It asserts that no two
  emitted samples share a sha256 and that no two same-month emitted samples
  differ in 1% of positions or fewer. It also rejects low-activity samples,
  samples that are 80% or more code 0, and output with fewer than five
  distinct 1..6 codes.
