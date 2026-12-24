# UCI 487 Gas Sensor Array Temperature Modulation: Figaro TGS 3870-A04 resistance (uint32, 100-ohm units)

Source: UCI Machine Learning Repository dataset 487, *Gas sensor array
temperature modulation* (Burgués and Marco, IBEC Barcelona; DOI
[10.24432/C5S302](https://doi.org/10.24432/C5S302)), licensed **CC BY 4.0**.
The dataset page says: "This dataset is licensed under a Creative Commons
Attribution 4.0 International (CC BY 4.0) license".

## Material

Fourteen temperature-modulated metal-oxide (MOX) gas sensors sat in a
250 cm³ PTFE chamber. They were exposed to 100 random CO (0-20 ppm) x
humidity (15-75 % r.h.) steps of 15 min each, after a 15 min synthetic-air
purge. Each experiment lasted 25 h and was repeated on 13 working days in
October 2016. The heaters cycle 0.9 V / 0.2 V (5 s / 20 s, then 5 s / 25 s).
Each sensor is read through a 1 MOhm load voltage divider at 5 V by an
Agilent HP34970A/34901A DAQ (15 bit) at 3.5 Hz. The published values are
resistances in MOhm with exactly 4 decimals.

The recipe keeps only **R1..R7, the seven Figaro TGS 3870-A04 units**. It drops
R8..R14, which are a different sensor model (FIS SB-500-12), and it drops the
time, CO, humidity, temperature, flow and heater-voltage columns. The result is
one sensor model, one read-out circuit, one heater protocol, one unit and one
lattice.

## Samples

- One sample is one day CSV x one TGS 3870-A04 unit: the complete ~25 h
  resistance series (about 295,000-315,000 values) in file row order.
  13 days x 7 units = 91 samples.
- Each value is `int(a)*10000 + int(bbbb)` for the cell `a.bbbb`. This is an
  exact integer in units of 100 ohm, and floats are never used. The values are
  stored as raw little-endian uint32.
  They range from a few hundred (0.03 MOhm during the hot pulse) to about
  1.8 million (180 MOhm). A large share of each sample is above 65,535.
- The source declares no missing values. Any cell that does not match
  `[0-9]+\.[0-9]{4}` is fatal, as is a zero, a row without 20 fields, or a
  header deviating from the documented 20 columns.
- Index rows also record the source member, the day, the sensor column, the
  min and max of the stored values, the distinct count, the modal fraction,
  the fraction above u16, and the sha256.

## Scripts

- `download.sh` fetches the API record and dataset page, then checks
  uci_id 487, the DOI, the R1-R7 = TGS 3870-A04 mapping, the CC BY 4.0 license
  name, and the absence of restriction wording. It then fetches the
  183,298,753-byte zip. The server **ignores Range requests**, so a failed
  attempt deletes the partial file and refetches the whole zip, up to 6
  attempts. Transfers are stall-bounded (`--speed-limit 1024 --speed-time
  120`), with no `--max-time`. The script checks the exact size and the pinned
  sha256 (see below), then validates the outer and inner zip structure and
  every member CRC, the 13 day CSVs, and each header (`scripts/tempmod.py
  check-archive`).
- `build.sh` checks the pinned sha256 and runs the parser self-test on a
  synthetic nested zip, including rejection cases. It then extracts the stored
  inner zip to `extracted/<id>/inner.zip` (CRC-checked) and writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_tempmod.py`) re-derives every sample
  independently. It reads the inner zip straight from the outer download, with
  `csv` + `decimal.Decimal` and an exponent == -4 check, and compares each
  sample element by element with the stored file. It also checks the sha256,
  value counts, the min and max of the stored values, non-degeneracy
  (>= 1,000 distinct values, modal share <= 0.5), the 91 samples and the
  manifest totals.

All Python runs with `python3 -I`, standard library only. The zip contents
are only parsed as data.

## Notes and caveats

- The server sends no Content-Length or ETag and ignores Range, so the sha256
  was pinned from the first driver-run download (2026-12-24):
  `cb5ce4a6af1a51b933d1979952d7845f0e9baac54e15a81a1e3599e8b85905d4`
  (183,298,753 bytes). download.sh, build.sh and verify.sh enforce it.
- Realized output: 91 samples, 26,902,120 uint32 values, 107,608,480 bytes
  (295,391-295,881 values per sample).
- The sample count is capped at 91 by the source: 13 days x 7 same-model
  units.
- The 4-decimal MOhm text is the published representation. The raw 15-bit
  DAQ voltage is not published.
