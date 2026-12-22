# eICU-CRD Demo 2.0.1: bedside-monitor SpO2 per ICU unit stay (uint8)

Source: PhysioNet, *eICU Collaborative Research Database Demo*, version 2.0.1
(<https://physionet.org/content/eicu-crd-demo/2.0.1/>, DOI 10.13026/4mxk-na84).
The project page says Open Access: "Anyone can access the files, as long as
they conform to the terms of the specified license". The license is the Open
Data Commons Open Database License v1.0. `LICENSE.txt` at the version root
holds the full ODbL text, and download.sh pins its sha256.

**Attribution (ODbL):** Contains information from the eICU Collaborative
Research Database Demo, which is made available under the ODC Open Database
License (ODbL). Cite Johnson, Pollard, Badawi & Raffa (2021), eICU
Collaborative Research Database Demo (version 2.0.1), PhysioNet,
https://doi.org/10.13026/4mxk-na84, and Pollard et al., Sci Data 5:180178
(2018). ODbL is share-alike: a publicly used derived database must also be
offered under ODbL.

## What is collected

The demo has over 2,500 ICU unit stays from 20 of the larger hospitals in the
Philips eICU telehealth program (US, 2014-2015), de-identified to HIPAA Safe
Harbor. The `vitalPeriodic` table holds values interfaced from bedside
monitors, each the median over a 5-minute interval. This recipe keeps one
column:

- `sao2`: peripheral oxygen saturation (SpO2) from pulse oximetry, as an
  integer percent. In a prefix probe it is blank in about 21-29% of rows. The
  mode is 96-97, the body sits at 90-100 with desaturation excursions, and a
  few values are 0.

Header (columns are addressed by name, never by position):

```
vitalperiodicid,patientunitstayid,observationoffset,temperature,sao2,heartrate,respiration,cvp,etco2,systemicsystolic,systemicdiastolic,systemicmean,pasystolic,padiastolic,pamean,st1,st2,st3,icp
```

- **One sample = one ICU unit stay** (`patientunitstayid`): all of its
  non-blank `sao2` values sorted by `observationoffset` (minutes from unit
  admission), written as `stay_<patientunitstayid>.bin`, one uint8 per value.
- **Threshold:** stays need at least 1,000 kept values (about 3.5 days of
  monitoring). Every qualifying stay is taken. The excluded-stay count is in
  `filtered/<id>/ingest_stats.json`. Most demo stays are shorter: in the probe
  prefix the median was about 265 values per stay.
- **Representation:** `native_numeric`. The integer percent is stored
  unchanged, with no scaling, delta or clipping.
- **Not emitted:** other vitalPeriodic columns (heart rate, respiration, ST,
  blood pressures, ...), demographics, and every other table. Those columns
  are different quantities, units and regimes.

## Missing values and edge cases

- Blank `sao2` is dropped and counted. There is no imputation, so gaps just
  shorten the stream.
- Tokens must be plain decimal integers 0..100. Decimals, signs, text and
  values above 100 are fatal in download, build and verify. They are never
  clipped or coerced.
- Stored zeros are kept as published (4 in the 4 MB probe prefix) and counted.
- Duplicate `(patientunitstayid, observationoffset)` among non-blank rows keep
  the smallest `vitalperiodicid`. Dropped and value-conflicting duplicates are
  counted. The 1 MB authoring probe had none; the full-file numbers come from
  the build.
- Duplicate `vitalperiodicid`, wrong field counts and header mismatches are
  fatal.

## Realized scope

From the full-table build (`filtered/<id>/ingest_stats.json`):

- 1,634,960 rows and 2,375 unit stays; 2,330 stays have any non-blank sao2.
- 193,260 blank sao2 tokens are dropped, leaving 1,441,700 non-blank values.
- Duplicate offsets: 1 extra row in the whole table. It is a non-blank
  duplicate with the same value (0 conflicting); the larger
  `vitalperiodicid` is dropped.
- No non-integer tokens and no values outside 0..100 anywhere in the table.
- Stored zeros: 1,555 in the whole table, 246 in the kept stays (0.03% of
  kept values). They are kept as published.
- **365 stays qualify** (>=1,000 values). 1,965 stays with sao2 fall below
  the threshold and are excluded (660,234 values).
- Output: 365 samples, **781,465 bytes** (= values). The shortest is 1,003
  values, the median 1,567 and the longest 12,990.
- Kept value distribution: the mode is 98, 100 is 21.5% of values, 90-100
  holds about 98%, and desaturations reach down to the 20s-40s.

## Scripts

- `download.sh`: fetches `SHA256SUMS.txt`, `LICENSE.txt` and
  `vitalPeriodic.csv.gz` (19,391,070 B). It pins size and sha256 for each,
  cross-checks the data digest against `SHA256SUMS.txt`, resumes with
  `curl -C -` under stall-based limits, then runs `check-download`, which
  decompresses (gzip CRC), checks the exact header and field counts,
  validates every sao2 token and requires at least 20 qualifying stays.
- `build.sh`: self-test on synthetic CSV (interleaved stays, blanks,
  duplicate offsets, negative offsets, CRLF, and rejection of `97.5`, `101`,
  `-1`, `NaN` and short rows), then a `csv.DictReader` build. Writes samples,
  `index/<id>/samples.jsonl` (standard fields plus `patientunitstayid`,
  `min`, `max`, `sha256`) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent parser (manual `split(',')`, columns found by
  header name) re-derives every qualifying stay and compares bytes. It
  checks index fields against the stored bytes, the manifest totals, the
  floors (>=10,000 values, median >=1,000), and degeneracy (<3 distinct
  values, duplicate content, more than 10% of stays with one value >=80%).
- `scripts/eicu_spo2.py`: all the logic, pure standard library.
