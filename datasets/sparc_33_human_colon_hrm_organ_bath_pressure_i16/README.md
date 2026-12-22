# SPARC 33 organ-bath colon high-resolution manometry (int16, 0.1 mmHg units)

Calibrated luminal pressure from a high-resolution manometry (HRM) catheter
with 1 cm sensor spacing, recorded at 10 Hz. The catheter was placed in entire
segments of human distal colon, excised during elective colorectal surgery and
kept in an organ bath (Dinning / Brookes lab, Flinders University). The
recordings contain spontaneous and propagating contractions and responses to
electrical field stimulation (EFS) and drugs. The source is SPARC / Pennsieve
Discover dataset 33 v3, *High resolution manometry*
(DOI 10.26275/ryft-516s, license label "Creative Commons Attribution" =
CC BY 4.0).

One sample is one recording. It holds the full time course of each kept
sensor, ordered oral to anal and stored sensor-major
(`[sensor_count, time_steps]`), as little-endian int16 = mmHg x 10
(units of 0.1 mmHg, the lattice every genuine sensor of the export uses).

## Source resolution (2026-12-21)

- `https://api.pennsieve.io/discover/datasets/33` gives version 3, license
  "Creative Commons Attribution", DOI 10.26275/ryft-516s, embargo false,
  status PUBLISH_SUCCEEDED, 407,823,635 B in total. `download.sh` re-checks
  these fields. Same license label and reading as the accepted
  `sparc_463_uromoca_bladder_pressure_raw_codes_u16`.
- An anonymous ListObjectsV2 on `33/files/primary/` returns 69 keys:
  `manifest.xlsx` plus one data `.txt` and one `_params.txt` in each of 34
  subject folders. Per-file size, `s3Version` and `sha256` come from
  `.../versions/3/files/browse`. Here `sha256` is the base64 of the plain
  SHA-256, confirmed on a downloaded file.
- `files/docs/Description_of_data_files.docx` gives the column layout:
  column 1 = time (s, 10 Hz), column 2 = marker channel, columns 3.. = sensor
  pressures, oral end first. It also notes that the params file carries the
  patient's date of birth and sex.
- **Export groups.** `scripts/probe_groups.py` takes three 64 KiB range GETs
  of each of the 34 recordings:
  - 22 recordings have a 0.1 s step, at most 2 decimals and a hundredths
    digit of only 5. They are kept: sub-32, 33, 34, 35, 36, 37, 38, 43, 46,
    48, 49, 50, 51, 52, 53, 54, 56, 57, 58, 59, 62, 63.
  - sub-01, 11, 13, 14, 15, 17, 39 and 41 export 3-decimal values, with
    hundredths digits 1-9 and offsets down to -1510 mmHg. This is a
    different processing chain, so they are excluded.
  - sub-27, 28, 29 and 31 have a 0.02 s step, although their params say
    10 Hz. A different sampling regime, so they are excluded.
- **Within-file structure**, from five 128 KiB range chunks per kept file:
  - The marker column is 0 with a few 1s.
  - 0 to 4 sensor columns per recording are exactly the mean of their two
    neighbours on every row. These are interpolated dead sensors (62 in all);
    sub-54 has none. Their values include 0.05 mmHg midpoints (hundredths
    digit 5).
  - Every genuine sensor reports on a 0.1 mmHg lattice (hundredths digit 0).
  - One more column is an **edge interpolation**: sub-49 sensor 21, the last
    column. It is the mean of sensor 20 and a sensor the export does not
    include. Evidence, from the full file:
    - `2*s21 - s20` is a clean 0.1 mmHg trace: -9.1 to -1.1 mmHg, 68
      distinct values, 49% zero first-differences, steps of 0 / ±0.1 / ±0.3 /
      ±0.4 mmHg like every genuine sensor.
    - s21's own steps are half-steps (±0.05 / ±0.15 / ±0.2 mmHg).
    - corr(s21, s20) = 0.975, against 0.876 for the genuine 19/20 pair.
    - The interpolated-sensor positions across recordings follow one catheter
      pattern, which puts this sensor at a catheter position no other
      recording exports.

    It held all 76,648 midpoints left after the interior drops. The recipe
    therefore drops any remaining column that contains a 0.05 mmHg midpoint,
    stores mmHg x 10, and fails if any kept token is off the 0.1 mmHg lattice.
  - No sensor column was constant or duplicated.
- **Params.** All 22 kept params files state `Sample rate (Hz) = 10`,
  `Units = " (mmHg)"` and `Sensor spacing = 1.000000`. Fifteen also state
  `Calibration status = "calibrated"`. The other seven (sub-46, 48, 53, 54,
  57, 62, 63) have no calibration-status line at all. They show the same
  units and lattice, so they are kept and flagged `not_stated` in
  `build_stats.json`.
- Realized scope: 22 samples, 43,273,216 values, 86,546,432 bytes. Samples
  hold 0.53-4.37 M values (12-26 kept sensors, 1.0-5.5 h each). 63
  interpolated columns were dropped: 62 interior (0-4 per recording) and
  1 edge (sub-49 sensor 21, so sub-49 keeps 18 of 21 sensors). No constant
  or duplicate columns. No kept value is a 0.05 mmHg midpoint. The largest
  top-value share is 4.5% (sub-37).

## Privacy handling

Upstream file and folder names (and the params files) contain the patient's
sex and date of birth. The recipe never stores them:

- `scripts/files.tsv` pins only the subject id, S3 object version, size and
  SHA-256.
- `scripts/resolve_keys.py` maps subject ids to keys from the bucket listing
  at download time.
- Files are saved locally as `sub-NN.txt` and `sub-NN_params.txt`.
- Only five acquisition fields of the params file are read.
- Samples, index and stats use `sub-NN` only. `verify.sh` fails if any
  source file-name token or demographic wording appears in them.

## Scripts

- `download.sh` checks the Pennsieve record (license evidence) and fetches
  the pinned docx and the bucket listing. It then downloads the 22 data and
  22 params files through versioned URLs (`curl -C -`, stall-bounded, no
  `--max-time`), 253,123,745 B in total. `scripts/validate_download.py`
  checks size, SHA-256, a numeric first row and the params fields. Invalid
  files are deleted, so a re-run refetches them.
- `build.sh` runs `scripts/hrm_build.py`. Per file it:
  - splits rows on `\r\n|\r|\n`, skips non-numeric lines, and asserts a
    constant column count, 0.1 s steps throughout, an integer marker, and
    <= 2-decimal tokens with a hundredths digit of 0 or 5;
  - drops constant, interior-interpolated (exact neighbour mean on every
    row), edge-interpolated (any 0.05 mmHg midpoint) and duplicate sensor
    columns;
  - asserts every kept token is on the 0.1 mmHg lattice and stores
    mmHg x 10 as int16 (fatal otherwise);
  - writes `sub-NN.bin` sensor-major.

  The index carries `sample_shape`, kept sensor numbers, the dropped
  interior (`dropped_interpolated_sensor_numbers`) and edge
  (`dropped_edge_interpolated_sensor_numbers`) sensor numbers, the unit,
  min/max code, distinct codes, the top-value (fill) share and the sha256.
- `verify.sh` runs `scripts/hrm_verify.py`, which re-derives each sample
  independently (`bytes.splitlines` + `Decimal`, second-difference
  classifier, Decimal x 10 integrality for the edge rule and for every kept
  token). It compares bytes and index fields, rejects degenerate output
  (fewer than 32 distinct codes, a kept sensor changing on fewer than 2% of
  steps, a fill share of 80% or more), checks manifest totals and stray files,
  and runs the privacy check.

## Notes and caveats

- Sensor counts differ between recordings (12-26 kept) because catheter
  coverage follows the specimen. Every value is the same quantity, unit and
  lattice from the same acquisition system.
- Baselines differ per sensor, and some recordings show slow drifts and
  handling or bath-change artefacts. These are kept as recorded.
- A recording that changes regime mid-file (a time gap, a new column count)
  makes the build fail rather than being silently cut.
- Nearest local families: the SPARC 463 UroMOCA bladder-pressure codes (u16,
  a different organ, sensor and representation), and the smooth i16
  families checked by Strict v2 (tide gauges, USGS gage height, PhysioNet
  CHARIS ICP). No gastrointestinal manometry exists locally or downstream
  (`novelty.py`, 2026-12-21).
