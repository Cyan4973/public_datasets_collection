# opendata_bcn_xarxasoroll_laeq_1min_ddb_u16

1-minute A-weighted equivalent continuous sound level (LAeq,1min) from the
fixed terminals of Barcelona's municipal environmental noise monitoring network
(*Xarxa de monitoratge de soroll ambiental*). There is one sample per
(installation, month) for calendar 2025, stored as little-endian `uint16` tenths
of a decibel.

## Source and license

- Dataset: Open Data BCN `xarxasoroll-equipsmonitor-dades`,
  <https://opendata-ajuntament.barcelona.cat/data/en/dataset/xarxasoroll-equipsmonitor-dades>
- License: CKAN `package_show` reports `license_id = CC-BY-4.0`,
  `license_title = "Creative Commons Attribution 4.0"`,
  `license_url = https://creativecommons.org/licenses/by/4.0/` (package
  metadata_modified 2026-10-06). The installation register package
  `xarxasoroll-equipsmonitor-instal` is CC-BY-4.0 too. Attribution: Ajuntament
  de Barcelona / Open Data BCN.
- Resources: the 12 monthly `2025_MM<Mes>_XarxaSoroll_EqMonitor_Dades_1Min.zip`
  files, 49.5–59.0 MB each and 663,717,881 bytes in total. Each is a
  single-member deflate ZIP holding one CSV of 392–467 MB.
  `sources.tsv` pins the CKAN resource id, the size (equal to the HTTP
  Content-Length), the ZIP member name, its uncompressed size and its CRC-32
  (read from the central directory), and the server Last-Modified
  (2026-04-01 for all 12). `discover.sh` regenerates the file from metadata
  only. CKAN publishes no checksums; `download.sh` records SHA-256 values in
  `download_plan.tsv`.
- The installation register `XarxaSoroll_EquipsMonitor_Soroll.csv` (112 KB,
  989 installations) is required by build and verify. It annotates the index
  (street, district, noise-source category `Font`, install/uninstall dates)
  and supplies the coordinates for the co-location rule (step 5 below). All
  237 retained installations appear in the pinned version. The register is a
  living file: `download.sh` only warns when its size or sha256 drifts.

## Schema (identical in all 12 months, checked by range probes)

```
Timestamp_UTC,Timestamp_local,Id_Instal,Nivell_LAeq_1min
2025-06-30T22:00:44Z,2025-07-01T00:00:44+02:00,496,67.7
```

- Each file covers one local (Europe/Madrid) calendar month, so it starts at
  22:00 or 23:00 UTC on the previous day.
- Rows are grouped by installation and time-ordered.
- Levels have exactly one decimal.
- **Two `Timestamp_local` forms (found at build time).** About 5.6 % of rows,
  all from some newer terminals (Ids ≥ ~9300, e.g. 9366, 9808, 10066, 20003+),
  write `Timestamp_local` as a UTC `Z` string identical to `Timestamp_UTC`
  (e.g. `2024-12-31T23:00:00Z,2024-12-31T23:00:00Z,9366,83.3`) instead of
  the `+01:00/+02:00` offset form. This is the same instant. The builder accepts
  the `Z` form only when it equals `Timestamp_UTC` and counts it
  (`local_ts_utc_form_rows` per sample and per month). verify checks that
  every row's local and UTC instants agree (0 mismatches). Every affected
  installation-month uses the `Z` form for all of its rows. The example rows
  inspected sit at :00 seconds; this was not checked exhaustively.

## Probe findings (4 MB prefix of 2025_07, 14 installations, 590,762 rows)

- **Cadence**: 60 s. Each installation reports at its own seconds offset,
  which drifts slowly (logger clock), so the `:44` seen in the first rows is
  not a network-wide grid. Some intervals are 61–62 s.
- **Outages**: occasional gaps, e.g. 61 min and 96 min.
- **Backlog bursts**: after some outages the terminal re-sends buffered
  minutes stamped about 0.5 s apart. This produces runs of rows 0–1 s apart,
  with some exact duplicate timestamps carrying different values. These are
  rare: ≤ 7 duplicate timestamps per installation-month in the probe.
- **Value range** in the probe: 34.6–94.7 dB. No malformed values were seen.
- **Installations 496 and 497** both had 44,580 rows. They are different
  terminals (Av. Paral·lel 115 vs 81, about 450 m apart) that share the same
  uptime. Only 684 of 44,580 minute values coincide, so neither is a clone.
- The register has no terminal-type field that separates fixed from temporary
  equipment. `Font` is the noise-source category (OCI = nightlife, TRÀNSIT =
  traffic, ZONA DE VIANANTS, …). Short campaigns appear as installation-months
  with few minutes and are handled by the ≥ 1,000-minute rule.

## Processing (`build.sh` → `scripts/xs_build.py`)

1. Stream each ZIP member without extracting it. The header must match
   exactly. A wrong field count, a blank line, or a malformed
   timestamp/Id_Instal is fatal.
2. Level text must match `ddd` or `ddd.d`. It is converted exactly to integer
   deci-decibels (`int(ddd)*10 + d`, no floating point) and must lie in
   200..1300 (20.0–130.0 dB).
3. Rows that fail step 2 are dropped and counted. So are rows whose UTC
   timestamp falls outside `[1st 00:00 UTC − 2 h, next 1st 00:00 UTC)`. More
   than 0.5 % such rows in any month is fatal.
4. Per installation-month: stable sort by `Timestamp_UTC` (a no-op on the
   published files), then keep the first published row per distinct
   timestamp. Same-value and conflicting-value duplicates are counted
   separately. Gaps are not filled and nothing is resampled; burst rows at
   distinct seconds stay in.
5. Retention per (month, Id_Instal). Drop the series if:
   - it has < 1,000 values;
   - it is constant;
   - one value covers ≥ 50 % of its minutes (stuck terminal);
   - it is a **co-located parallel twin**: another installation registered
     at exactly the same `Latitud`/`Longitud` was kept, and the two
     `[first, last]` UTC spans overlap by ≥ 50 % of this series' span.
     The pass runs greedily, most values first, ties to the lower Id.
     Sequential replacements at the same point (old terminal removed,
     new one installed mid-month, little overlap) are all kept;
   - it is byte-identical to an already-retained installation of the same
     month (ascending Id).
6. Write `samples/<id>/laeq_1min_ddb_u16/<month>_instal_<id5>.bin`, plus
   `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. The index
   records per sample: gap, duplicate and burst counts; first/last UTC; min;
   max; sha256; and the register annotations. The stats file records
   per-month counts and the dropped installation lists.

`verify.sh` (`scripts/xs_verify.py`) re-derives everything independently,
using the `csv` module, `datetime.fromisoformat`, a tuple-key sort and
set-based de-duplication. It compares sample bytes, index fields, the
ingest_stats drop lists and counts, and the manifest `sample_count` /
`total_size_bytes`. It requires unique sha256 values and non-degenerate
series (min < max within 200..1300), and checks that `Timestamp_local` and
`Timestamp_UTC` give the same instant.

## Build findings and realized scope

- 92,543,319 source rows; 2,213 installation-months seen; 0 malformed lines.
- 9,171 rows dropped (0.010 %), all from three faulty-terminal episodes:
  - 7573 in 2025_04: `-29.2` × 623 and 7.1–7.2 dB × 3,836;
  - 20007 in 2025_08/09: 9–10 dB × 4,662;
  - 726 in 2025_06: 15.6–15.8 dB × 16.

  The month-level fatal threshold (0.5 %) was never approached. The surviving
  minutes of those installation-months are kept. 20007/2025_08 keeps a
  minimum of exactly 20.0 dB, i.e. a few low readings sit just above the
  cut-off.
- Duplicate timestamps: 638 with conflicting values and 6 with the same
  value, across the whole year. The first published row is kept.
- Retention drops: 5 short, 0 constant, 0 stuck, 63 co-located parallel
  twins, 0 byte-identical.
- The co-located twins are pairs such as 9167/9808 (same point, both about
  44.6 k minutes every month), 9767/20004 (Pl. del Sol 2), 8911/10066
  (C. Ferran 7) and 8906/20019 (Rbla. Raval 15). In an index-aligned check,
  such pairs had 2–15 % equal minute values against about 1 % for random
  pairs, and hourly means within about 0.3–1 dB. They are distinct instruments,
  not byte clones, but they are redundant views of the same sound field, so
  only the longer series is kept.
- **Realized: 2,145 samples (installation-months) from 237 installations,
  90,352,162 values, 180,704,324 bytes; median 43,539 values per sample
  (minimum 1,022).**
- Values span 20.0–109.4 dB; the typical per-sample range is about
  38–91 dB. The largest top-value share is 0.12 (7573/2025_04).

## Scope and exclusions

- Calendar 2025 only, all installations that pass the retention rules.
- **2026 excluded**: from 2026_03 on, the monthly ZIPs jump to 227–349 MB,
  against 49–59 MB in 2025. The header is unchanged (checked on 2026_03), so
  the jump is probably a network expansion or a cadence change. It is
  unverified, and the files are excluded to keep one fixed, fully published
  calendar year.
- **2024 not taken**: it is the same regime, and one year already gives about
  185 MB, well above the downstream per-family sampling budget.
- The 2015–2023 `1Hora` semester files hold hourly aggregates, a different
  quantity, and are not used.

## Representation

`derived_operational_numeric`: the published decimal text on a 0.1 dB lattice
is stored as an exact fixed-point integer, unit 0.1 dB(A). Values need more
than 8 bits (about 350–950 in practice).
