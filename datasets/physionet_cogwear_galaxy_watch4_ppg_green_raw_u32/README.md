# PhysioNet CogWear: Samsung Galaxy Watch4 PPG green raw counts (uint32)

Raw green-LED photoplethysmography (PPG) counts from the Samsung Galaxy Watch4
wrist optical heart-rate sensor, from the PhysioNet **CogWear** release
("Can we detect cognitive effort with consumer-grade wearables?", project slug
`consumer-grade-wearables`, version 1.0.0, published 2023-03-31).

- One sample = one complete `samsung_bvp.csv` recording (one volunteer x
  session x condition), the `PPG GREEN` column, little-endian `uint32`.
- One primary series: `cogwear_galaxy_watch4_ppg_green_counts_u32`.
- Realized: 84 samples, 495,622 values, 1,982,488 bytes; 20 subjects
  (pilot 7 subjects / 14 recordings, survey-gamification 13 subjects /
  70 recordings); 811 to 10,800 values per recording, median 6,055 (one
  recording, survey 11 post cognitive_load, is below 1,000 values).

## Source and license

- Landing page: <https://physionet.org/content/consumer-grade-wearables/1.0.0/>
- Files: anonymous PhysioNet open-data S3 mirror
  `https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/1.0.0/`
  (also `https://physionet.org/files/consumer-grade-wearables/1.0.0/`).
- License: **Open Data Commons Open Database License v1.0 (ODbL)**.
  `LICENSE.txt` in the release starts with `## ODC Open Database License (ODbL)`
  and the project page says "Anyone can access the files, as long as they
  conform to the terms of the specified license."

### ODbL attribution and share-alike notice

This collection contains information from the CogWear database
(<https://doi.org/10.13026/5f6t-b637>), which is made available under the
Open Database License v1.0
(<https://opendatacommons.org/licenses/odbl/1-0/>). Any public use of the
extracted samples must credit the database:

> Grzeszczyk, M. K., Blanco, R., Adamczyk, P., Kus, M., Marek, S.,
> Pręcikowski, R., & Lisowska, A. (2023). CogWear: Can we detect cognitive
> effort with consumer-grade wearables? (version 1.0.0). PhysioNet.
> RRID:SCR_007345. https://doi.org/10.13026/5f6t-b637

and the standard PhysioNet citation (Goldberger et al., Circulation 2000).
ODbL is share-alike: an adapted database derived from this one that is
publicly distributed must be offered under ODbL, and this notice must be kept.

The release holds de-identified human physiological data. The study was
approved by the AGH University of Science and Technology Ethics Committee
(IRB 3/2022), and only subjects who gave written consent to public release
are included. Only the PPG waveform is emitted.

## What is collected and why

The release README says `samsung_bvp.csv - PPG Green signal from Samsung Galaxy
Watch4`. In 86 of the 92 `samsung_bvp.csv` files the header is exactly
`PPG GREEN,time`. Each value is an integral count printed as `2217901.0`, and
the time column is the watch's epoch time stamp with millisecond resolution,
at a ~40 ms (~25 Hz) step.

The two study arms are kept in one series. They use the same watch model and
the same logger, and they have the same DC level and scale: the median
recording mean is 2.14 M counts (pilot) vs 1.98 M (survey), and the median
recording span is 347 k vs 401 k. `verify.sh` fails if the ratio of the two arm
medians leaves 0.8-1.25.

Excluded files:

| file(s) | rule | reason |
|---|---|---|
| `pilot/{1,5,7}/{baseline,cognitive_load}/samsung_bvp.csv` (6) | not fetched (pinned `skip_hr_raw_sensor` in `scripts/ppg_files.tsv`) | header `Samsung HR Raw Sensor,time`; values are denormal float32 prints (`2.720177e-39`), likely sensor counts reinterpreted as float bits, but the 7-digit decimals do not map back exactly to integers (85% miss), and time stamps are whole seconds. It is a different encoding and logger, not the same material. |
| `survey_gamification/17/pre/baseline` | time sort would move a row more than 200 positions | two streams covering the same 3-minute window are spliced into one file. The first 4,627 rows are flat (std 175 counts, not pulsatile) and the last 4,510 rows are normal PPG. |
| `survey_gamification/20/pre/cognitive_load` | duplicate payload | byte-identical to `20/pre/baseline`, with the same SHA-256 in `SHA256SUMS.txt`. |

Empatica E4 BVP/EDA/temperature, Muse EEG band powers, questionnaire, response
and Stroop files are not downloaded (different devices or quantities).

## Conversion

1. `download.sh` fetches `SHA256SUMS.txt`, `LICENSE.txt` and `README.md`,
   each pinned by SHA-256, plus the 86 CSVs (13,233,001 B, each pinned by size
   and SHA-256 in `scripts/ppg_files.tsv` and cross-checked against
   `SHA256SUMS.txt`). It then validates every CSV semantically.
2. `build.sh` parses each CSV and rejects the whole run on any defect: wrong
   header, wrong field count, an empty, NaN, non-integral, zero or >= 2^32
   value, a malformed time stamp, or fewer than 500 rows.
3. **Row order.** The watch logger writes about 3% of rows 1 to 60 positions
   out of time order (local swaps within a Bluetooth batch). Rows are
   stable-sorted by their own millisecond time stamp, and ties keep file order.
   This lowers the waveform's total variation in every kept recording (median
   ratio 0.89, max 0.97), so it restores sampling order rather than inventing
   one. Counts are otherwise unchanged: no scaling, detrending, filtering or
   resampling.
4. The values are written as raw little-endian `uint32`, one file per
   recording: `<arm>_<subject>_[<pre|post>_]<condition>.bin`.
5. Time gaps (> 1 s between consecutive time-ordered rows; 18 recordings have
   one, max 35.9 s) are counted in the index, and the recording is kept whole.
6. Time stamps only order rows within a file. As absolute dates they are
   unreliable (watch clock): pilot files read Oct/Dec 2025, after the 2023
   release, and some survey files read 2019 or 2020-01-01.

The time column is not emitted, as primary or auxiliary.

## Numeric character

- Values range from 1,126,391 to 3,351,036. All exceed 2^20 and 26.7% exceed
  2^21, so three bytes carry information and the top byte is always zero.
  `uint32` is the smallest standard width that holds them.
- Each recording has a large DC level with a cardiac pulsatile component of
  thousands to tens of thousands of counts, plus contact or motion drift.
  Per-recording spans range from 84,005 to 1,220,641 counts.
- There are no logger holds: the longest run of equal neighbors is 2, and only
  1,185 neighbor pairs out of 495,538 are equal.

## Verification

`verify.sh` re-parses every CSV independently of `build.sh`. It uses manual
line splitting, a `<digits>.0` regex instead of `float()`, time stamps derived
from `float()` instead of string arithmetic, and a tuple sort instead of a key
sort. It then compares the packed bytes, index statistics, exclusions,
aggregate SHA-256, the arm DC ratio, the repository floors and the manifest
totals. Both parsers and both ordering paths are selftested on synthetic CSVs,
including out-of-order rows, spliced streams and malformed values.

## Files

- `download.sh`, `build.sh`, `verify.sh`: protocol scripts (honour `DATA_DIR`,
  log under `$DATA_DIR/logs/<id>/`).
- `scripts/cogwear_ppg.py`: pure-stdlib helper (selftest, plan,
  check-downloads, build, verify).
- `scripts/ppg_files.tsv`: all 92 `samsung_bvp.csv` paths with size, SHA-256
  and fetch/skip decision.
