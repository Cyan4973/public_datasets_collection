# OOI RCA Axial Seamount BOTPT Nano-Resolution 20 Hz bottom pressure (float64)

Absolute seafloor bottom pressure, in psia, from the Paroscientific Nano-Resolution
quartz pressure sensor of the OOI Bottom Pressure and Tilt instrument
**BOTPTA301**. The instrument sits in the central caldera of Axial Seamount
(Regional Cabled Array site RS03CCAL-MJ03F, about 1520 m deep, about 2253 psia).
It logs `NANO,P` records at 20 Hz, printed with 6 decimals (1e-6 psia). One
sample is one complete raw daily log, which gives about 1.73 M float64 values
(about 13.8 MB) per day.

- Source: <https://rawdata.oceanobservatories.org/files/RS03CCAL/MJ03F/BOTPTA301/>
- Scope: 22 days, one on the 15th of every second month from 2021-02 to 2024-08.
  When the 15th is not a complete log, the next complete day of the same month
  is used (2022-02-17, 2022-06-18, 2023-08-17, 2023-12-16, 2024-02-19).
  `sources.tsv` pins the URL, size, ETag and Last-Modified of each file.
- Download: 2,342,147,007 bytes. Expected primary output: about 22 × 1.73 M × 8 B
  ≈ 304 MB.
- License: OOI Data Use Policy (broad written grant, NSF/OOI acknowledgement
  required), the same terms as the accepted OOI VEL3D and OPTAA recipes. See
  `manifest.toml`.

## Record format

The raw log is ASCII, one record per line:

```
NANO,P,2023/06/15 00:00:00.050,2253.270496,2.739328681     <- kept: field 4 = pressure (psia)
LILY,2023/06/15 00:00:00, 255.195,-165.637,202.78,  3.53,11.80,N9676   <- tilt, skipped
IRIS,2023/06/15 00:00:01, -0.8062, -2.5836, 8.07,N9914                  <- tilt, skipped
HEAT,2023/06/15 00:00:01,0000,-001,0006                                 <- heater, skipped
```

Per 4 MB window there are about 64.8 k NANO,P lines, 3.2 k LILY, 3.0 k IRIS and
1.2 k HEAT. Only the pressure column is emitted. The Nano sensor temperature
column (field 5) and the timestamps are not emitted.

## Policies

- **Natural record = whole daily file.** The file is not trimmed to its UTC
  date. The port agent rotates the file within a few seconds of midnight, so
  the edges of a file belong to the neighbouring days. From 2021-12 onward a
  file typically starts with up to about 3 s of the previous day. In 2021-02
  to 2021-10, files start 5–13 s after midnight and end with the first
  1–13 s of the next day. At least 99.98% of each file's rows (checked:
  `on_date_rows` ≥ 99%) are dated on the file's own day. Consecutive files are contiguous, not
  overlapping: the 2023-06-15 file ends at 23:59:59.150 and the next one starts
  at 23:59:59.200. Selected days are two months apart, so no value appears in
  two samples.
- **Single instrument.** Only BOTPTA301. The sibling BOTPTs (A302 eastern
  caldera, A303 international district, A304 ASHES) sit at other depths, which
  means other pressure offsets, and are not mixed in.
- **20 Hz era only.** From 2024-09 the same logger writes NANO,P at 1 Hz
  (about 16 MB/day files). That is a different cadence regime and is excluded.
- **Missing values.** Nothing is imputed. Malformed or out-of-range
  (outside 2200–2300 psia) NANO,P lines are skipped and counted; a file fails if
  there are more than 200 of them. Logger gaps stay as gaps: probes saw a few
  5 s gaps per hour in 2021. Repeated or out-of-order timestamps are kept in
  file order and counted; more than 0.1% fails the day. Each day needs at least
  1,700,000 kept rows (nominal 1,728,000). `filtered/<id>/ingest_stats.json`
  records the per-day counts.
- **Width.** The printed values have 10 significant digits. A float32 round
  trip errs by up to 1.2e-4 psia, about a quarter of the median 20 Hz step
  (about 4.4e-4 psia), so float64 is the honest width.

## Probe notes (2026-11-29)

- 4 MB range windows of the 2021-03-15 and 2024-07-15 files:
  - 2021-03-15: 64.8 k rows, 0 malformed, about 60 k distinct values,
    zero-delta fraction 0.07%, median |Δ| 4.2e-4 psia.
  - 2024-07-15: 64.8 k rows, 0 malformed, about 56 k distinct values,
    zero-delta fraction 0.05%, median |Δ| 4.4e-4 psia.
  - The window levels (about 2254.6 psia in 2021, about 2253 psia in 2024)
    mostly reflect the tidal phase of each 4 MB window. See the build results
    below for the daily means.
- Gaps: 5.05–5.15 s gaps occur a few times per hour in 2021. The 2024 window
  had none.

## Build results (2026-11-29, full 22-day build)

- 22 samples, 37,955,866 values, 303,646,928 bytes. Rows per day range from
  1,702,951 (2021-02-15) to 1,728,010; the median is 1,727,942.
- Daily means: 2253.86–2253.96 psia in 2021 and 2253.64–2253.82 psia in 2024,
  so the drift over 3.5 years is a few tenths of a psia. Daily sd is
  0.58–1.29 psia (tides), and daily ranges fall within 2251.2–2255.7 psia.
- 1.0–1.3 M distinct values per day. Values repeat from one row to the next
  0.055–0.075% of the time, and the longest run of identical values is 3.
- No malformed rows, except one truncated line ('NANO,P,20' / 'NANO,P,202')
  on each of 2024-06-15 and 2024-08-15, which is skipped. No out-of-range
  values and no repeated or out-of-order timestamps.
- Gaps (any step other than 50 ms): 2021-02 to 2021-06 have 116–249 per day
  (mostly about 5 s, max 8.25 s), which is why those days have 1.70–1.72 M
  rows. Later days have 2–6. 2023-02-15 has one 356.9 s outage (1,720,811 rows). Gaps are
  kept as gaps, not filled.

## Scripts

- `discover.sh`: metadata only. It fetches the monthly listings, runs
  `scripts/select_days.py`, HEADs the chosen files, and prints `sources.tsv`.
- `download.sh`: checks each ETag, then fetches with resumable curl
  (`-C -`, stall-based abort). It runs `botpt.py check-file` on each file and
  writes `download_plan.tsv` with SHA-256 hashes.
- `build.sh`: runs the `botpt.py` selftest on synthetic input, then builds the
  samples, `index/<id>/samples.jsonl` and the ingest stats.
- `verify.sh`: `scripts/verify_botpt.py` uses a separate parser (comma split,
  character checks, exact integer micro-psia / 1e6). It checks:
  - byte-exact equality of every sample with the re-derivation
  - the index rows, download hashes and manifest totals
  - the mean pressure scale (2240–2265 psia)
  - degeneracy: at least 10 k distinct values, sd > 0, and no run of more than
    200 identical consecutive values
