# BatteryDigitalTwin EV fleet BMS per-cell voltages (uint16 mV)

This recipe collects the per-cell voltages reported by the battery management
system (BMS) of 30 electric vehicles. Each vehicle has a traction pack of 102
LFP cells in series. The source logs one frame about every 10 s while the
vehicle is on or charging. Each frame holds all 102 cell voltages in pack
order. One sample is one complete calendar day of one vehicle. Its valid
frames are written in time order and flattened frame-major (102 values per
frame) as native millivolt codes in little-endian uint16.

## Source and rights

- Hugging Face dataset `BatteryManagerX/BatteryDigitalTwin`, pinned to commit
  `db92286f67df66a7af5ef80684991f09eaf395d1`. It holds 30 files,
  `vehicle11.csv` to `vehicle40.csv` (0.70 to 4.37 GB each, 39.5 GB in
  total), plus `README.md`.
- License: Apache-2.0. The whole dataset card (`README.md`, 28 bytes,
  sha256 `98b45ea8…4b74`) is the front matter `---\nlicense: apache-2.0\n---`.
  The HF API reports `cardData: {"license": "apache-2.0"}` and the tag
  `license:apache-2.0`.
- Provenance caveat: the uploader created the repository on 2026-10-09 and
  says nothing about where the data comes from: no collector, fleet operator,
  paper or upstream release. This recipe does not name an origin. The column
  names (`cell_battery_voltage`, `cell_battery_total`,
  `chargeable_energy_storage_temperature_probe_values`, `vehicle_status`,
  `charge_state`) look like the fields of the Chinese GB/T 32960 EV
  remote-monitoring messages. That is an observation about the schema, not a
  sourcing claim.
- No personal data. Vehicles appear only as `vehicleNN`, and the files have
  no GPS, VIN, plate or driver columns.

## Source format

The files are pandas CSV exports with 17 columns: `,acqtime,soc,total_voltage,
total_current,max/min_temperature_value,..._temperature_probe_values,
..._probe_number,cell_battery_voltage,cell_battery_total,
battery_cell_voltage_highest/lowest_value,vehicle_status,charge_state,speed,
mileage`. `cell_battery_voltage` is a quoted numpy-style list such as
`"[3.315 3.316 ...]"` that wraps over 9 lines, so the parser uses
`csv.reader` and does not split on newlines. Volts have at most 3 decimals,
which puts the values on a 1 mV lattice. Rows are mostly in time order, with
short out-of-order bursts of re-sent frames.

## Download: one fixed mid-file window per vehicle

The scope is bounded on purpose. Downstream takes about 100 MB per family,
and the whole source would give about 10 GB of uint16. `download.sh` therefore
range-fetches one window of **40,000,000 bytes** from each of the 30 files.
Each window starts at the largest MiB multiple at or below `file_size / 2`.
The offsets are in `scripts/windows.tsv`, and the total is 1.2 GB. The
windows come from the middle of the files rather than the start because
probes found the start of about a third of the files corrupted (see below).
In 25/50/75/99 % probes of all 30 files, the middle was clean.

The checks in `download.sh`:

- the size and sha256 of the README, plus its license line;
- the HF tree at the pinned commit (file sizes and LFS oids) against
  `windows.tsv`;
- HTTP 206 on every range response, with a `Content-Range` total equal to
  the pinned file size;
- `scripts/validate_window.py` on each window: ASCII text, at least 10,000
  rows, at least 98 % of rows with 17 fields, at least 90 % with 102 cells,
  dates between 2024 and 2026.

A full-file LFS sha256 cannot check a partial window. The `window_sha256`
column is therefore filled from the first download, and `download.sh`,
`build.sh` and `verify.sh` enforce it after that. `SHA256SUMS` is written to
the download directory.

## Frame and day policy

- Each window loses its leading fragment and its last (possibly cut) row.
  Frames dated on the window's first or last calendar day are dropped,
  because those days are partial.
- A frame is valid if it has 17 fields, `cell_battery_total == 102.0`,
  exactly 102 cells, and every cell is 0 or in 2000..4000 mV. This rejects:
  - blank rows, which hold only the index and `acqtime`;
  - rare 1-cell rows;
  - misdecoded frames. In some files (e.g. vehicles 12, 13, 23, 38 in
    2024), slots 0..7 hold protocol header words such as `0x0066` or
    `0x4848`, which print as 18.504 V. That shifts the real cells by 8
    slots, and numpy sometimes prints such frames in scientific notation.
    Every such frame has an out-of-range slot, so it is dropped whole.
- An in-range frame whose values are off the 1 mV lattice is fatal; none is
  expected.
- Inside a day, exact duplicate rows (all fields but the pandas index) are
  removed. Frames are then stably sorted by `acqtime`.
- A day is kept if it has at least 360 frames (about 1 h of driving or
  charging), at least 20 distinct mV values, and its most common value covers
  less than 50 % of its values. Days that fail are mostly parked at rest
  (e.g. 13 distinct values over 11 h); they are listed in
  `filtered/<id>/dropped_days.tsv`.
- 0 mV is the source's missing cell reading. It is kept natively and counted
  per sample (`zero_count`).
- Only the cell voltages are emitted. Temperature probes, pack voltage,
  current, SOC, speed and mileage are left out (different quantities).

## Outputs

- `samples/<id>/cell_voltage_mv_u16/vehicleNN_YYYY-MM-DD.bin`: uint16 LE,
  `102 × frame_count` values.
- `index/<id>/samples.jsonl`: the standard fields, plus `vehicle`, `date`,
  `frame_count`, `first/last_acqtime`, `out_of_order_frames`, `zero_count`,
  `min_nonzero_mv`, `max_mv`, `distinct_values`, `top_value`, `top_share`,
  `sha256`, `source_file` and `source_window_offset`.
- `filtered/<id>/ingest_stats.json`: per-vehicle drop counts by reason.
  `dropped_days.tsv` lists the dropped days.

## Scripts

- `download.sh`: curl only. Resumable: missing ranges are appended to a
  `.part` file.
- `build.sh` → `scripts/build_cells.py`: csv.reader, exact decimal-string
  conversion to mV.
- `verify.sh` → `scripts/verify_cells.py`: an independent decode path
  (byte-level row cutting, a hand-written quote-aware field splitter,
  `float()` with a 1e-6 lattice residual check). It byte-compares every
  sample and checks the index, the dropped days, the policy, degeneracy
  (< 80 % single value) and the manifest totals. It also prints the
  zlib-6 ratio spread.

## Realized scope (build of 2026-12-21)

- 284 vehicle-day samples from 28 of the 30 vehicles: 129,675,252 values,
  259,350,504 bytes, 1,271,326 frames. Days run from 2025-04 to 2025-08.
- Vehicles 20 and 35 give no sample. Each of their windows spans only two
  calendar days, and both are dropped as edge days. Vehicle 23 gives 1 day
  and vehicle 38 gives 3.
- 5 interior days failed the policy and are listed in `dropped_days.tsv`.
  1,552,205 rows were parsed in total. Dropped: 272,485 edge-day frames,
  4,561 blank rows, 442 exact duplicates, 114 frames with an out-of-range
  cell and 21 frames whose cell count was not 102. No in-range frame was off
  the 1 mV lattice.
- Values per sample range from 40,902 to 2,001,240 (median 443,190).
  Non-zero cells span 2,493 to 3,656 mV. 41,362 values (0.03 %) are 0 mV
  missing readings, spread over 216 samples. In the strict_v2 sampler, the
  most common value covers 8.75 % (`mode_share`); the largest per-sample
  `top_share` is 38.6 %.
- Cadence: most vehicles log about every 10 s, some days every 12 to 15 s.
  On the kept days, vehicles 23 and 38 (July 2025) log every 2 s. In those
  frames the BMS refreshes the cell array in groups of 4 cells per message,
  so consecutive frames often repeat most cells. This is how the source
  logs; the recipe keeps it as is and does not resample.
- zlib-6 ratio across samples: min 2.89, p10 3.44, median 4.24, p90 6.53,
  max 24.29.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict STRONG, no
  clone. The nearest family is MIT-BIH ECG v2 (fdist 0.386); the next is the
  OpenNeuro EyeLink pupil area u16 (fdist 0.394, d_bf 0.045, c_top3 0.050,
  not a clone because fdist is far above 0.15). best_bf 5.05 with top op
  `zl.range_pack`, production gap -12.5 %. No downstream power or voltage
  u16 family is among the 10 nearest.
