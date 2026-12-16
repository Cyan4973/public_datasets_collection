# MESSENGER MAG raw EDR, full-rate 20 sps fluxgate counts (Z, X), int16

Raw three-axis fluxgate magnetometer samples of NASA's MESSENGER spacecraft
in Mercury orbit, from the NASA PDS PPI collection
`MESS-E/V/H/SW-MAG-2-EDR-RAWDATA-V1.0`. Each daily science table
`MAGSCIyydddhhmm_V<n>.TAB` is a PDS3 FIXED_LENGTH ASCII table (43-byte CR LF
records) with columns `TIME_TAG` (MET s, F14.2), `ACTUAL_RANGE` (0 = 1530 nT,
1 = 51300 nT), `SAMPLE_X`, `SAMPLE_Y` and `SAMPLE_Z`. The label says the
samples are signed integer counts, with DN - 65536 when DN > 32768. That is
the native 16-bit two's-complement telemetry word, printed as ASCII.

## Scope

- Up to 24 whole days at 20 samples/s, one per slot, with at least 20
  required. The slots are spread evenly over the 1,235 eligible
  Mercury-orbit days from 2011-04-04 to 2015-04-29, covering orbit years 1
  to 5. `candidates.tsv` pins 7 ranked candidates per slot: the evenly
  spaced day, then the 6 following eligible days (the preceding days for the
  last slot). Each candidate is pinned with ROWS, size and MD5. The days
  `download.sh` keeps are listed in `$DATA_DIR/downloads/<id>/selected.tsv`.
  Each day has about 1,727,700 to 1,728,000 rows (a full day is 1,728,000).
- Two primary series. Each emits one little-endian int16 sample per day, with
  every row in row order:
  - `sample_z_i16`: `SAMPLE_Z`. This axis is dominated by Mercury's dipole and
    has large positive excursions near periapsis.
  - `sample_x_i16`: `SAMPLE_X`. This axis swings through both signs.
- `SAMPLE_Y` is left out as the sibling of X. `TIME_TAG` is used only for the
  cadence gate and is not emitted.
- Totals: about 41.5 M values and 83 MB per series, about 166 MB primary.
  The exact figures in `manifest.toml` are the realized build. The kept download is about 1.78 GB of tables
  plus about 0.25 MB of labels and documents.

## Selection and gates

- `discover.sh` and `scripts/select_days.py` select the days. A day is
  eligible when it has a single product, falls in the "71M" listing size
  class (the size of a full 20 sps day), has `TARGET_NAME = MERCURY` in
  `INDEX.TAB`, starts on or after 2011-04-04 and has an MD5 in
  `CHECKSUMS.TXT`. The selection fills 24 evenly spaced slots with ranked
  candidates whose labels pass the check: the layout must be as expected and
  ROWS must be at least 1,725,000.
- The sampling rate is commandable, so the cadence is checked three times,
  in download, build and verify. TIME_TAG must strictly increase, the median
  step must be 0.05 s, at least 99.5 % of steps must be exactly 0.05 s, and
  no step may be shorter than 0.05 s.
- Range: every row must have `ACTUAL_RANGE = 0`. A table with even one
  range-1 row (the 51,300 nT range, a different count scale) is refused as a
  whole, never row-filtered. For example, the first pinned 2012-03-28 day has
  1,200 range-1 rows.
- Day choice per slot: `download.sh` keeps the first ranked candidate that
  passes every check. It deletes a table that fails the range or cadence
  check, records it with the reason in `rejected.tsv`, and tries the next
  candidate. A size or MD5 mismatch is fatal. `verify.sh` checks every kept
  day against its pins, and checks that every lower-ranked candidate of the
  slot appears in `rejected.tsv`.
- `download.sh` checks the label ROWS and PRODUCT_ID, the exact size
  (ROWS x 43) and the CHECKSUMS.TXT MD5. It then runs the full parse in
  `scripts/mag_tab.py validate`.
- `verify.sh` decodes the tables independently, using fixed label column
  offsets rather than `split(',')`. It compares the samples byte for byte and
  checks the index fields, sha256, int16 range, manifest totals and
  degeneracy (at least 200 distinct values, and at least 50 % of steps must
  change the value).

## License

NASA SMD open scientific data policy. The data are a NASA PDS PPI archive
with anonymous access and no use restriction in the labels or volume
documents. See `manifest.toml`.

## Novelty and risks

- No MESSENGER MAG recipe exists at any width. The only orbital
  magnetometer in the corpus is `gfz_gracefo_fgm_acal_bnec_f64`, which holds
  calibrated float64 values in Earth orbit. The nearest 16-bit magnetometer
  material is the MEG Vectorview i16 family, a different instrument and a
  different signal.
- The ASCII source carries all three axes plus a time tag, so only about 9 %
  of the download is kept. No leaner raw source exists; the CDR holds
  calibrated floats instead.
- X and Z could be flagged as siblings. If so, keep Z.
