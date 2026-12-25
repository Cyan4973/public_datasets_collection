# physionet_cpap2022_venturi_respiratory_flow_f64

Respiratory airflow (`Flow [L/s]`, inspiration positive, expiration negative,
100 Hz) from the PhysioNet open-access database *Pressure, flow, and dynamic
thoraco-abdominal circumferences data for adults breathing under CPAP therapy*
(`pressure-flow-circum-cpap` 1.0.0, University of Canterbury CPAP2022 trial,
CC BY 4.0, DOI 10.13026/25q9-y416).

30 healthy adults breathed through a CPAP mask circuit with a custom
bi-directional Venturi flow device in series, normally (about 60 s), panting
(about 30 s) and deeply (about 60 s), at PEEP 0 (ZEEP), 4 and 8 cmH2O. The
publisher's MATLAB pipeline turned the inspiratory and expiratory Venturi
differential pressures into one signed flow signal and published one processed
CSV per subject x PEEP x breathing pattern.

## What is collected

- One sample per processed trial CSV: all 269 files listed under
  `processed-data/` in the release `SHA256SUMS.txt` (30 x 9 = 270 minus the
  absent Subject 16 `4cmH2O_deep` file).
- Series `cpap2022_venturi_flow_lps_f64`: the `Flow [L/s]` column, located by
  header name, every row in stored time order, each decimal token parsed with
  `float()` (nearest IEEE-754 double) and packed `<d`. Output
  `samples/<id>/cpap2022_venturi_flow_lps_f64/<P>cmH2O_<type>_S<nn>.bin`.
- Not emitted: Pressure (different quantity), V_tidal (running integral of
  Flow), InspInd (indices), Chest/Abd (processed encoder circumferences; the
  tape-encoder modality is already collected from the sibling Canterbury
  project `respiratory-dataset` as
  `physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16`), all of
  `raw-data/` (ADC codes of the differential pressures), `subject-info.csv`.
  The sibling Canterbury projects are not mixed in.

## Conversion choices

- **Signed zeros.** The source prints deadband samples as `-0` (mostly on the
  expiratory side) or `0` (about 5-28% of rows per probed trial). `-0` is kept
  as IEEE negative zero (`0x8000000000000000`), i.e. exactly what `float()`
  returns; no normalisation. Distinct-value and repeat statistics in the index
  are computed on 8-byte patterns, so `-0.0` and `0.0` count separately.
- **Exclusions.** A trial is dropped whole only if some Flow token is not a
  finite number, it has no rows, or its Flow is bit-constant. A wrong header or
  a row with other than 7 fields is fatal. Time-lattice anomalies are recorded
  in `filtered/<id>/ingest_stats.json`, not fatal.
- **File names.** The publisher's file names use `cmH20` (digit zero) while the
  folders use `cmH2O`; the pinned list is taken verbatim from `SHA256SUMS.txt`.

## Width

Flow has no integer code: it comes from a non-linear Venturi calibration of
10-12-bit differential-pressure ADC codes, giving a finite dictionary of
full-precision doubles printed with up to 15 significant digits (probe: 348 to
1,519 distinct values per trial). These are not float32-exact (only the zeros
are), so float64 is the faithful container.

## Scripts

- `discover.sh` + `scripts/cpap_discover_pins.py`: how `scripts/cpap_pins.py`
  was generated (SHA256SUMS.txt + the nine directory listings).
- `download.sh`: about 123.3 MB. It fetches the 269 CSVs plus the README,
  LICENSE, SHA256SUMS and landing page. Each file is pinned by size and SHA-256
  and fetched with a resumable, stall-bounded curl. Afterwards
  `scripts/cpap_download_check.py` checks the files' content.
- `build.sh` -> `scripts/cpap_build.py` (csv.reader + float()).
- `verify.sh` -> `scripts/cpap_verify.py`, an independent re-derivation. It
  uses its own splitter and an exact integer decimal parser. It compares bytes,
  index, stats and manifest totals.
- `scripts/cpap_synth.py`: synthetic trials for the parser self-tests.

Realized output (first build, 2026-12-25): 269 samples, 1,320,692 values,
10,565,536 bytes, 0 trials excluded. Values per trial: min 663, median 5,509,
max 12,091. Flow range [-1.96842098882407, 1.90315882135237] L/s. 282,711
values are exact zeros (188,022 of them negative zero). No Time values fell off
the 0.01 s grid.
