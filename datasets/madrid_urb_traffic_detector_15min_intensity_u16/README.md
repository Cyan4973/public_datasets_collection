# Madrid urban traffic measurement points: 15-minute flow intensity (uint16 veh/h)

Per-measurement-point road-traffic **flow intensity** (`intensidad`, vehicles
per hour, native integer) at 15-minute integration, for the City of Madrid's
**urban (`tipo_elem = URB`)** traffic measurement points. One sample covers one
measurement point over one calendar month: its accepted 15-minute values in
time order, stored as little-endian `uint16`. The months collected are April, July and
October 2026. January 2026 was also downloaded, but it was dropped at build
time because the publisher imputed it (see below).

- Source: Ayuntamiento de Madrid, *Tráfico. Histórico de datos del tráfico desde
  2013*, CKAN package `208627-0-transporte-ptomedida-historico` on
  <https://datos.madrid.es/>.
- Licence: CC BY 4.0. The CKAN record reports `"license_id": "cc-by"`,
  `"license_title": "Creative Commons Attribution 4.0 International (CC BY 4.0)"`
  and `"license_url": "https://creativecommons.org/licenses/by/4.0/legalcode.es"`,
  with author Ayuntamiento de Madrid. `download.sh` re-checks the licence and
  keeps `package_show.json`.
- Field definitions come from the publisher's PDF
  `estructura_ds_contenido_trafico_historico.pdf` (version October 2023, also
  downloaded):
  - `intensidad` is the number of vehicles in the 15-minute period, expressed
    in vehicles/hour (divide by four to get the vehicle count). A negative
    value means no data.
  - `error`: `N` = no errors or substitutions, `E` = some integrated samples
    had non-optimal quality, `S` = some samples were fully erroneous and were
    not integrated.
  - `periodo_integracion` is the number of samples received and integrated in
    the period.

## Resources

`resources.tsv` pins each monthly ZIP: CKAN resource id, size, CKAN MD5, and
the single member's name, CRC32 and sizes (read from the central directory with
a 64 KiB tail range request). Resource numbers do not follow from the month:
`208627-156/159/162` are 04/07/10-2026. An unknown number returns an
HTML page, which the size probe, the ZIP-magic check and the MD5 check all
reject.

| month | bytes | member uncompressed |
|---|---:|---:|
| 04-2026 | 93,580,595 | 797,191,364 |
| 07-2026 | 94,916,310 | 814,847,220 |
| 10-2026 | 96,206,607 | 814,568,914 |

The total download is about 286 MB, including the ~240 KB CKAN record and the
1 MB PDF. Each CSV member is about 800 MB. It is streamed line by line with
`zipfile` and never extracted to disk.

## What is kept and why

- **January 2026 is not used.** The build of `01-2026` (resource
  `208627-153`, which the first download fetched) showed publisher-side
  imputation:
  - every URB row has `periodo_integracion = 15` and `error = N`, and slot
    coverage is 99.7 % (the other months have 0.6-0.9 M partial periods and
    about 96 % coverage);
  - gaps are filled with flat plateaus: there are 1,384 runs of exactly 12
    identical non-zero values starting at 13:xx (one 3-hour outage block),
    plus runs of up to 53;
  - 139 detectors carry zero-filled runs of a day or more.

  Because this is filled data hidden behind clean flags, the month was
  removed from `resources.tsv` rather than filtered.

- **URB only.** The same files also hold the M-30 ring-road measurement points,
  `tipo_elem` `C30` and `M30`. They are a different road class and a different
  integration regime. C30 rows have 5-sample periods, and their values are
  5-minute counts ×12: 99.8 % of non-zero values are multiples of 12, and about
  42 % of values are zero. M30 rows carry `vmed` and blank error flags. Both are
  counted and skipped. Mixing them in would break the family's lattice and
  scale homogeneity.
- **Only `intensidad` is emitted.** `ocupacion` (a % of time) and `carga` (a
  synthetic 0-100 congestion index computed by an undisclosed per-junction
  formula) are different quantities. `vmed` is 0 for URB. None of them is
  emitted, and nothing is mixed into the intensity stream.
- **Row policy** (the same in `build.sh` and `verify.sh`):
  - `error != 'N'` (E, S, blank): dropped and counted.
  - Negative `intensidad` (the documented no-data value): dropped and counted.
  - `periodo_integracion = 0` (no samples): dropped and counted.
  - **Partial periods (`periodo_integracion` 1-14) are kept.** The source
    already normalises them to veh/h. On the probe, the median ratio of a
    partial value to the mean of its two full-period neighbours was 0.94-1.03
    for `periodo` 3-14, against 0.99 for full periods. They are therefore the
    same quantity on the same scale. Dropping them would cut holes that are not
    in the source. It would also remove about a quarter of the detectors under
    the coverage rule (in the probe, 25 % of detectors had more than 37 %
    partial periods, mostly between 02:00 and 07:00). This departs from the
    screener's suggestion to drop partial periods; the tallies in
    `ingest_stats.json` (`urb_accepted_by_periodo_integracion`) show how much
    of the output they make up.
  - **DST fall-back hour.** On 2026-10-25 the wall-clock hour 02:00-02:59
    occurs twice. The source does not duplicate rows: it merges both hours into
    single rows labelled `fecha` 02:00 through 03:00 (inclusive), with
    `periodo_integracion` 16-30, still in veh/h. These 19,178 URB rows are kept.
    The window (last Sunday of October, 02:00-03:00) is computed, not
    hard-coded.
  - **Any other `periodo_integracion > 15` row excludes its detector-month
    (`integration_anomaly`).** April 2026 has 1,137,077 such URB rows on 1,073
    detectors, all dated 2026-04-01 to 04-13, at about 41 % of those detectors'
    rows. Their values are on a different scale. Daytime median, days 1-12 vs
    days 15+: 0.39 for affected detectors, against 0.78 for unaffected
    detectors over the same Easter-affected window. That is about half the
    normal level. All 1,073 detector-months are excluded. July and October
    have none.
  - `intensidad > 65535`: two glitch rows on one detector (10-2026, 67,914 and
    67,075 veh/h). They are held as 65535 in memory and their detector-month
    always fails the spike rule, so no capped value is ever emitted.
  - Timestamps must be `YYYY-MM-DD hh:mm:ss`, inside the file's month and on
    the 15-minute grid. Other rows are dropped and counted.
  - Duplicate `(id, fecha)` rows keep the first row in source order. None were
    seen in the probe; the realized count is in `ingest_stats.json`.
  - Gaps are never filled or interpolated. Malformed rows above 0.1 % are fatal.
  - Realized row tallies: no URB row in April, July or October had
    `error != 'N'`, a negative value, `periodo = 0`, an off-grid or
    out-of-month timestamp, a malformed field or a duplicate `(id, fecha)`. The
    drop rules are kept as guards.
- **Synchronized publisher constant fill (row level, before inclusion).** After
  `(id, fecha)` dedup and slot ordering, every URB detector seen in the month
  (all of them, kept or not) is scanned for maximal runs of 5 or more
  consecutive slots that hold one identical non-zero value. `C(s)` is the number
  of detectors with such a run starting at slot `s`. Any slot with
  `C(s) >= 50` (`SYNC_FILL_MIN_DETECTORS`) is a synchronized fill start, and
  every row of every run of 5 or more slots that starts there is dropped as
  missing. Nothing is filled or interpolated. Natural clusters in July and October never exceed 11
  detectors, so the rule fires only in April:

  | flagged start (wall clock) | slot | detectors `C(s)` | rows dropped | typical run |
  |---|---:|---:|---:|---|
  | 2026-04-01 11:00 | 44 | 978 | 9,783 | 10-12 slots |
  | 2026-04-01 11:15 | 45 | 119 | 1,071 | 9 slots |
  | 2026-04-09 20:45 | 851 | 67 | 2,752 | ~41 slots |
  | 2026-04-10 19:45 | 943 | 356 | 2,136 | 6 slots |
  | 2026-04-10 20:00 | 944 | 766 | 3,830 | 5 slots |

  In total, 19,572 rows are dropped on 1,196 April detectors. Of these,
  17,784 rows are on the 1,088 detector-months that end up emitted, which now
  have gaps at these times; the rest were on detectors excluded anyway (mostly
  `integration_anomaly`). The 04-09 20:45 freeze was earlier caught as whole
  detector-months by `stuck_run`. With the row-level rule, its 67 detectors lose
  about 41 slots each and most of them now pass inclusion (`stuck_run` drops
  from 109 to 42 in April). This is the same imputation class that got January
  dropped. The longer 2026-04-17 08:45 freeze (43 detectors, about 295 slots)
  stays below the 50-detector threshold and is still excluded whole by
  `stuck_run`. July and October drop zero rows.
- **Detector-month inclusion.** Rules are applied in this order to the rows
  that remain, and the first failure is recorded in `ingest_stats.json`:
  1. `integration_anomaly` (see above).
  2. `low_coverage`: fewer than 90 % of the month's `days × 96` slots.
  3. `constant`.
  4. `single_value_fill`: one value fills 80 % or more of the sample.
  5. `stuck_run`: 16 or more consecutive slots (4 h) with one identical
     non-zero value. This catches unsynchronized publisher constant fill
     during central outages, for example the 43 detectors that froze from
     2026-04-17 08:45 for about 295 slots. The 2026-04-09 20:45 freeze
     (67 detectors, about 41 slots) is removed earlier, row by row, by the
     synchronized-fill rule. In October the longest such run in the data is
     13 slots.
  6. `dead_day`: 96 or more consecutive zero slots.
  7. `spike`: a maximum above 10,000 veh/h, or above 3 × the detector-month's
     p99 (`sorted[int(0.99*(n-1))]`) while also at least 2,000. Example: a
     detector with p99 = 419 that reports 32,987, or the burst of
     20,000-67,000 veh/h on detector 5432 on 2026-10-10.
  8. `duplicate`: among the detector-months of one month that pass rules 1-7, any
     pair whose values are equal on 95 % or more of their common slots
     (slot-aligned) is treated as one measurement point published twice.
     The lower id is kept and the higher one is excluded. The build generates
     candidates by hashing fully present 60-slot windows at slots 500, 1200,
     2000 and 2500, then compares the full aligned series. `verify.sh` uses its
     own random 6-slot band hashing (64 bands). Realized pairs, also listed in
     `ingest_stats.json`:
     - 4290 / 4291: byte-identical in April and July.
     - 6531 / 10472: 99.76 % / 99.90 % / 99.80 % equal in April / July / October.
     - 6567 / 6587: 99.35 % / 99.70 % equal in July / October.

     That is 7 samples removed. The closest pair left in the output is 5994 / 5995,
     at 88-93 % positional equality. It is below the threshold and kept.

  | month | URB detectors | kept | anomaly | low cov. | stuck | dead | spike | fill | duplicate |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
  | 04-2026 | 4,379 | 3,068 | 1,073 | 184 | 42 | 1 | 8 | 1 | 2 |
  | 07-2026 | 4,376 | 3,954 | 0 | 403 | 2 | 0 | 13 | 1 | 3 |
  | 10-2026 | 4,389 | 3,918 | 0 | 455 | 0 | 0 | 13 | 1 | 2 |

  **What fill may remain.** After the synchronized-fill rule, the largest
  cluster of kept detectors whose run of 5 or more identical non-zero values
  starts at the same slot is 11 in April, 10 in July and 11 in October.
  `verify.sh` fails if any month reaches 20. Runs shorter than 16 slots that
  are not synchronized across 50 detectors are kept, because they cannot be
  told apart from genuine flat traffic, for example at low night-time flows.
  The positional run histogram of the output, an upper bound because runs
  across gaps are merged, looks like this:
  - Runs of 5-9 values are about as common in April as in the other months.
  - Runs of 10-13 values are somewhat more common in April: 22 / 28 / 13 / 11,
    against 20 / 9 / 2 / 2 in July and 13 / 6 / 7 / 5 in October.

  So a small amount of unsynchronized April fill, roughly 50 runs, may survive.

## Output

- Samples: `samples/<id>/urb_detector_15min_intensity_vehph_u16/<YYYY-MM>_<id6>.bin`.
  Each is a uint16 LE array of length ≤ 2,880 (30-day months) or ≤ 2,976
  (31-day months).
- Index: `index/<id>/samples.jsonl`, with the standard fields plus `month`,
  `detector_id`, `slots_in_month`, `coverage`, `min` and `max`.
- Tallies: `filtered/<id>/ingest_stats.json`, with per-month row counts by
  `tipo_elem` and by drop reason, the `periodo_integracion` histogram,
  detector counts, exclusions, and global value statistics (max, zero share,
  shares of non-zero values divisible by 2/4/12, top values).

**Realized:** 10,940 samples and 31,910,365 values (63,820,730 bytes). Median
length is 2,950 values (of at most 2,880 or 2,976). The maximum is 5,845
veh/h, 1.30 % of values are zero, and there are 4,213 distinct values. The
card's estimate of about 12,500 was not reached: one month was dropped, and
the April anomaly and freeze exclusions removed more.

## Homogeneity notes

- On the full output:
  - **Value distribution.** Of non-zero values, 50.3 % are even, 29.5 % are
    multiples of 4 and 10.5 % are multiples of 12, so there is no ×4 or ×12
    lattice. No sample has more than 99 % multiples of 4.
  - **Rounding sub-flavour.** Per sample, the share of multiples of 4 has a
    median of 0.25, an 80th percentile of 0.36, a 90th of 0.50 and a maximum
    of 0.62. So about 20 % of detectors show a soft bias toward multiples of 4
    (about 50 %), likely controller-side rounding. Those detectors still emit
    odd values and values that are not multiples of 4. It is the same quantity,
    unit, cadence and network, so they are kept in the family.
  - **Scale.** The per-sample maximum has a median of 666 veh/h, a 99th
    percentile of 3,107 and a global maximum of 5,845.
  - **Lattice guard.** `verify.sh` fails if, over the whole output, more than
    90 % of non-zero values are even, more than 50 % are multiples of 4, or
    more than 30 % are multiples of 12.
- All samples share one unit (veh/h), one 15-minute cadence, one detector
  technology (urban inductive loops via SICTRAM) and one city network.

## Novelty

There is no Madrid or datos.madrid.es source in `datasets/`, `staging/` or the
registry. The nearest 16-bit families measure other quantities:
- `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`: loop occupancy scan
  counts, at 20 s.
- `london_lcl_smart_meter_halfhourly_wh_u16`: half-hourly household Wh.
- `epa_campd_hourly_unit_gross_load_mw_u16`: hourly power-plant MW.

This is the first per-detector road vehicle flow-rate family. Whether it
separates from those diurnal count-like families is decided by the Strict v2
gate.

## Scripts

- `download.sh`:
  1. Checks the licence in the CKAN record and cross-checks CKAN size/MD5.
  2. Fetches the description PDF.
  3. For each ZIP: a one-byte range probe (the `Content-Range` total must equal
     the pinned size), then a resumable `curl -C -` with a stall-based abort.
  4. Runs `scripts/madrid_zip_check.py`: ZIP magic, single-entry EOCD, pinned
     member name/CRC32/sizes, MD5 equal to the CKAN hash, and a full inflate
     with the expected header. It records the SHA-256.
- `build.sh` → `scripts/madrid_build.py`: byte-level `split(';')` parser,
  stdlib only.
- `verify.sh` → `scripts/madrid_verify.py`: an independent re-derivation with
  `csv.reader` and `datetime.fromisoformat`. It byte-compares every sample and
  checks index rows, all tallies, manifest counts, floors, non-degeneracy and
  the lattice guard. It re-derives the synchronized-fill slots and row counts
  with its own run-start scan. It re-derives the duplicate pairs with its own
  random-band hashing and fails if they differ from the build's. Two guards
  run after the build: one fails if 20 or more kept detectors share a fill-run
  start slot, the other if any two emitted samples of a month are 95 % or more
  slot-aligned equal.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/madrid_urb_traffic_detector_15min_intensity_u16/`.
