# CEEW Mathura/Bareilly household smart meters: energy per 3-minute interval (uint8 Wh)

Source: Agrawal, S. et al. (Council on Energy, Environment and Water), *High
frequency smart meter data from two districts in India (Mathura and
Bareilly)*, Harvard Dataverse, doi:10.7910/DVN/GOCHJH, version 2.0
(released 2021-11-22). License: **CC0 1.0**. This is the Dataverse
`latestVersion.license` field, `rightsIdentifier = CC0-1.0`, and
`download.sh` re-checks it on every run.

## What is collected

The CEEW study "What Smart Meters Can Tell Us" put smart meters in nearly
100 urban households in two districts of Uttar Pradesh: Mathura (meters
`MHxx`) and Bareilly (`BRxx`). Every 3 minutes each meter reports the energy
consumed in the interval (`t_kWh`, 3 decimals), plus average voltage, current
and frequency. The data is published as six per-district-year CSVs:

| file id | file | size (bytes) | access |
|---|---|---|---|
| 5425325 | Bareilly 2019 (Jul–Dec) | 142,557,800 | `.tab`, fetched with `?format=original` |
| 5425310 | Bareilly 2020 | 323,383,946 | CSV |
| 5425314 | Bareilly 2021 (Jan–Mar) | 192,682,564 | CSV |
| 5425311 | Mathura 2019 (May–Dec) | 175,494,264 | CSV |
| 5425313 | Mathura 2020 | 182,625,294 | CSV |
| 5425312 | Mathura 2021 (Jan–Feb) | 26,711,040 | `.tab`, fetched with `?format=original` |

The single primary series `ceew_meter_interval_energy_wh_u8` stores
`t_kWh * 1000` as exact integer watt-hours in uint8. That is the native
0.001 kWh lattice: a pure unit scaling, reversible as `v/1000`. One sample is
one meter's contiguous block in one district-year file (a *meter-year*),
values in stored row order. Gaps from outages or lost communication are left
as they are: no fill, no resampling. A zero reading is real meter output, and
during supply outages it comes with zero voltage.

The voltage (~230 V at 0.01), current and frequency (~50 Hz at 0.01) columns
do not fit 8 bits and are not emitted. The daily `Aggregated` tables are not
used. Mathura and Bareilly belong to one program, use the same meter type and
cadence, and publish on the same 1 Wh lattice, so they form one series.

## Exclusion rules (whole meter-year, never trimmed)

The rules are applied in this order. Every meter-year and its outcome is
listed in `filtered/<id>/meter_years.tsv`.

1. empty
2. any negative value
3. any value > 255 Wh. No clipping is done. The DDI maxima are 288 Wh for
   Bareilly 2019 and 232 Wh for Mathura 2021, so a few meter-years drop out.
4. fewer than 1,000 values
5. one value holding >= 80% of the values. This drops dead or offline
   meters, which show long all-zero stretches (a screener probe of Bareilly
   2020 BR09 had 8,573 consecutive zeros), and near-idle meters.

Missing-value policy: a row whose `t_kWh` is blank or a missing token
(`NA`, `NaN`, `null`, …) is skipped and counted (`missing_rows_skipped`).
Probes found none. Any other non-decimal token, or a value off the
0.001 kWh lattice, is fatal.

Structural checks (fatal): exact 6-column header, 6 fields per row, meter
code `BRdd` or `MHdd` matching the district, each meter in exactly one
contiguous block per file, timestamps `YYYY-MM-DD HH:MM:SS` and
non-decreasing within a block. Duplicate timestamps are counted and
reported, and those rows are kept in stored order.

## Scripts

- `download.sh`: fetches the dataset JSON and checks version 2.0 RELEASED,
  CC0 1.0, and the pinned labels, sizes and MD5s. Then it fetches the ReadMe
  and the six CSVs with
  `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into
  `.part` files. Every access URL 303-redirects to a presigned S3 URL, where
  HEAD returns 403, so the script only GETs. Each file must match its pinned
  size, its Dataverse MD5 (for the two ingested `.tab` files, the MD5 and
  `originalFileSize` of the original upload) and the exact header.
  Total ≈ 1.043 GB.
- `build.sh`: `scripts/ceew_meter.py build` (csv module + `Decimal`) writes
  `samples/<id>/ceew_meter_interval_energy_wh_u8/<district>_<year>_<meter>.bin`,
  `index/<id>/samples.jsonl` (standard fields plus district, year, meter,
  first/last timestamp, source rows, skipped and duplicate counts, min/max
  from the stored bytes, sha256) and `filtered/<id>/meter_years.tsv`.
- `verify.sh`: `scripts/verify_samples.py` re-derives everything on its own,
  with a byte-level line splitter and integer-only decimal conversion. It
  rechecks every exclusion decision, every byte, the index fields and the
  manifest counts. It rejects constant, dominated (>= 80%) or byte-identical
  samples and checks the acceptance floors.

## Caveats

- Realized build: 241 meter-years, 216 kept (112 Bareilly, 104 Mathura),
  18,442,679 bytes. Lengths run from 6,240 to 172,800 values, median about
  83,000. Excluded: 21 with a value > 255 Wh, 3 dominated by zeros
  (>= 80%), 1 with fewer than 1,000 values. Built output had 0 skipped
  missing rows and 0 duplicate timestamps. Per-sample zero share has a
  median of about 15% (10th to 90th percentile: 3% to 44%). The largest
  single-value share is 74%.
- Selection bias: the "> 255 Wh, drop whole" rule removes the heaviest
  consumers (peaks above about 5.1 kW per 3 minutes, often AC homes). The
  series therefore covers low and medium-load households, and its maxima
  never pass 255.
- Extraction ratio: about 1.04 GB of CSV yields about 18.4 MB of uint8.
  No leaner official source exists. Dataverse column subsetting only works
  on the two ingested files.
- Closest local precedent: the UCI household power sub-metering u8 series
  (integer Wh per minute from three sub-circuits of one French house,
  dominated by zeros). This recipe is whole-house energy per 3 minutes from
  about 100 Indian homes, with outage runs. The modality is the same
  (energy load series) but the source and content are new.
- Meter-years are calendar-year slices cut by the publisher, so one meter
  contributes up to three samples (2019, 2020, 2021).
