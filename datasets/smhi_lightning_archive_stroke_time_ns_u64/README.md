# SMHI lightning archive: per-stroke discharge time (UTC ns, uint64)

Every located lightning return stroke in the SMHI open-data lightning archive
(Blixtdata, the Swedish lightning location system, TLP central processor),
with its UALF time fields recombined exactly into nanoseconds since
1970-01-01 UTC. There is one raw little-endian `uint64` sample per UTC day with
at least 1,000 strokes, and rows stay in published file order.

- Source: <https://opendata.smhi.se/lightning/archive>, API
  `https://opendata-download-lightning.smhi.se/api/version/latest`
- License: CC BY 4.0 (Creative Commons Erkännande 4.0 SE), attribution to SMHI
  (terms: <https://www.smhi.se/data/om-smhis-data/villkor-for-anvandning>;
  the dataset ISO record
  <https://opendata-catalog.smhi.se/md/976ce831-f136-4ace-9b2e-826f1bce9625>
  points to those terms)

## Era (one regime)

- The SMHI metadata documents a change of central processor from LP2000 to
  TLP on 2014-06-18 06:59:59 UTC. Data on the two sides are not comparable.
- Within the TLP era, the `nanoseconds` field changed from full 1 ns
  resolution to an exact 256 ns lattice. The author probe (2026-12-21) fetched
  every day from 2020-10-01 to 2021-05-31:
  - every day with data up to 2021-01-31 has 0-2% multiples of 256
    (2020-10-12: 2 of 262; 2021-01-22: 0 of 71);
  - February 2021 has no strokes;
  - every day from 2021-03-01 on is 100% on the lattice (2021-05-13: 10,455
    of 10,455).

  Later probes (2022-07, 2024-07-15, 2025-07) were also 100% on the lattice.
- Pinned range: 2021-03-01 to 2026-11-30, inclusive. The end is the last
  complete month at authoring.
- `verify.sh` asserts `value % 256 == 0` for every stored value. Because
  10^9 is a multiple of 512, this is the same as `nanoseconds % 256 == 0`.
  A day with any off-lattice value would be excluded whole and listed; this
  is not expected to happen.

## Selection

Every calendar day in the range is fetched. Days with fewer than 1,000 strokes
are skipped, including the many header-only winter days. They are listed in
`filtered/<id>/build_stats.json`, with the header-only days counted
separately.

Realized (build 2026-12-21): 2,101 days scanned, 3,015,393 strokes in total.
- 328 samples kept, with 2,928,402 values (23,427,216 bytes).
- Samples per year: 48 in 2021, 39 in 2022, 64 in 2023, 64 in 2024, 60 in
  2025 and 53 in 2026.
- Values per sample range from 1,002 to 72,418 (median 4,404).
- 1,773 days skipped, 1,213 of them header-only.
- 0 days excluded as off-lattice.
- Distinct values are at least 99.5% of each sample.

## Conversion

```
value = calendar.timegm((year, month, day, hours, minutes, seconds, 0, 0, 0)) * 10**9 + nanoseconds
```

- All arithmetic uses exact Python integers; no floats are involved.
- Values are written as little-endian uint64.
- Rows are kept in published order, with no sorting, deduplication or delta
  coding. The files are only approximately time-sorted (2021-05-13 has 2,721
  order inversions in 10,455 rows), and identical timestamps occur.
- No leap second falls in the era; a `seconds = 60` row is fatal.
- Only the time is emitted. lat/lon/peakCurrent/ellipse and the sensor fields
  are low-precision decimals or small integers, not 64-bit material.

## Download

`download.sh` walks `year/<Y>.json` and `year/<Y>/month/<M>.json`. Every
calendar day in the range must be listed, which yields 2,101 days. It then
fetches each `day/<D>/data.csv`:

- requests are sequential and 0.3 s apart;
- curl runs with retries and a stall bound, and no hard time limit;
- each file is validated before it is moved into place: exact header, 25
  fields, UALF version 0, integer time fields, row date equal to file date,
  no leap-second rows, and a final newline;
- the rows, bytes and sha256 of every file go to
  `download_inventory.tsv`, which `verify.sh` checks.

Realized transfer: 288,702,267 bytes of day CSVs plus 1,244,513 bytes of
listings (2026-12-21 run, 1,981 s).

## Strict v2

Full output (build phase, `zlsim.py gate`): verdict STRONG, not redundant.

- best_bf is 2.64, against a production geomean of 2.34 (gap -12.5%).
- The top op is `zl.range_pack`.
- The nearest families are:
  - `crossref_indexed_ts_u64` (downstream): fdist 0.474, d_bf 0.156;
  - `hisparc_station_shower_trigger_ext_timestamp_ns_u64`: fdist 0.527;
  - `jpl_cad_jd`: fdist 0.544;
  - `hf_olmo_power_telemetry_phase_start_mono_ns_i64`: fdist 0.553.

The author ran a probe on 40 lattice-era days with at least 1,000 strokes
(2021-05, 2022-07, 2024-07-15, 2025-07). The verdict was OK, not redundant.

- The nearest family is `hisparc_station_shower_trigger_ext_timestamp_ns_u64`:
  fdist 0.352, d_bf 0.33, c_top3 0.36.
- The next nearest is `jpl_cad_jd`, at fdist 0.38.
- Production gap is -9.3%.

## Modification notice (CC BY 4.0)

The data were changed:

- only the time columns were extracted;
- they were recombined into one integer nanosecond count;
- the result was split per UTC day.

Source: SMHI.

## Files

- `download.sh`, `scripts/download_helper.py`: walk the listings, fetch the
  day files, validate them and write the inventory.
- `build.sh`, `scripts/build_samples.py`: write the samples,
  `samples.jsonl` and `build_stats.json`.
- `verify.sh`, `scripts/verify_samples.py`: an independent re-derivation and
  the checks.
