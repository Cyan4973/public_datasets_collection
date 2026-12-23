# PhysioNet PEEP study: rotary-encoder chest-circumference tape counts (uint16)

Source: *Respiratory dataset from PEEP study with expiratory occlusion*,
PhysioNet `respiratory-dataset` 1.0.0 (University of Canterbury, 2023),
DOI [10.13026/d767-e709](https://doi.org/10.13026/d767-e709), CC BY 4.0.

80 adults (healthy people, asthmatics, smokers and vapers) breathed on CPAP
while PEEP was stepped from 4 to 12 cmH2O in 0.5 cmH2O steps of 30 s each,
with rapid expiratory occlusions, bracketed by 60 s without CPAP. A
venturi flow meter, two rotary-encoder dynamic circumference tapes (chest
and abdomen) and EIT were recorded. The flow meter and tapes went through an
Arduino read by MATLAB (`Code/DataCollection_30MAR23.m`) at ~100 Hz, saved
as raw counts in `PQ_rawData/Subject{N}_raw.csv`.

## What is collected

One primary series, `chest_circumference_counts_u16`: the
`Chest circumference` column of each `Subject{N}_raw.csv` (README.txt:
`'Chest_counts' - Chest circumference`), i.e. the chest tape spool position
in quadrature encoder counts (4 x 1024 counts/rev), unchanged, as
little-endian uint16. One sample per subject, rows in file order, ending
at the end of the trial (92,554-110,012 values, ~15.5-18 min at ~100 Hz).

The values move in steps of ±1 to a few counts with each breath, on a
subject-specific offset (19,172-35,546 across samples). Equal consecutive
values are native: 36-98% of deltas are zero (median 72%). The most
frequent value is at most 5% of any sample.

Caveat: the previous build reported a ~16% mode share and attributed it to
slow breathing motion. That was wrong. It came from the post-trial idle
tail (see below), which is now cut.

Not collected, on purpose:
- the abdominal tape counts: same device, same regime, a sibling clone;
- the three pressure ADC channels: a different regime (14-bit sensor ADC),
  not mixed into this family;
- `PQ_rawData/Subject{N}.csv` (float mm conversions), `Processed_Dataset/`,
  `EIT_rawData/`, `subject-info.csv` (not downloaded at all).

## Row policy

- Trailing padding: MATLAB preallocates `zeros(100*timeLength,1)` and sets
  `time = t - t(1)`, so unfilled rows read `-1.487,0,0,0,0,0,0,0`. The
  maximal trailing block of rows with time < 0 and all five sensor columns
  0 is removed (117-16,262 rows per file in the full build).
- Inside the recording, a row is kept iff its chest count is in 1..65535.
  Dropped rows are counted as `empty` (all sensors 0) or `corrupt` (garbled
  serial frames such as `-69,-1`, where the abdominal column also reads -1).
  Probes: Subject33 7 dropped (1 empty, 6 corrupt), Subject57 1, Subjects 1
  and 10 none.
- Post-trial idle tail: `Code/DataCollection_30MAR23.m` always logs a
  fixed `timeLength = 1200` s window, but the trial ends at ~1008 s
  (~925 s for Subject 27). Afterwards both tapes freeze and the flow
  channel returns to its zero-flow baseline. The rule: in the kept chest
  series (file order), find the first run of identical consecutive kept
  values that is at least 3,000 long (30 s), and cut the series at the
  start of that run. The run and everything after it are dropped. If there
  is no such run, nothing is cut. Nothing else is trimmed or smoothed. The
  30 s threshold was chosen after inspecting the data. The longest constant
  run left in any emitted sample is 2,835 values (Subject 53); Subject 28
  has 2,568.
  Realized: 75 of 76 emitted subjects are cut, at 925.3 s for Subject 27
  and 1007.5-1099.9 s for the others, removing 1,306,517 values in total.
  Subject 42 is not cut. Its file stops at ~1037 s, so its frozen tail is
  only 2,801 values (28.0 s, from t = 1009.1 s), below the threshold. That
  sample therefore still ends in a 28 s constant block, a known residual.
  The cut row index, the source time of the cut and the number of
  truncated values are recorded per subject in the index rows
  (`trial_end_row_index`, `trial_end_time_s`, `truncated_values`) and in
  `ingest_stats.json`.
- Non-integer sensor cells or a header other than the exact source header
  (with its spellings `differenrtial`, `crossectional`) are fatal.
- Keep rule per subject: >= 60,000 values (600 s, half the logger window;
  every complete trial lasts >= 925 s), >= 20 distinct values, mode share
  < 0.90, and dropped non-padding rows <= 1% of the data rows before the
  cut point. Excluded:
  - Subjects 43 and 44: chest = 0 while the other sensors are live (tape
    not reporting). Subject44 reads 0 throughout; Subject43 reads 0 until
    t ~1077 s, then 1. The download step only checks header and integer
    format, not the range.
  - Subject 21: after the trial the chest count runs down from ~28,200
    (t ~1033 s) to ~23,000 (t ~1037-1039 s), then through 0 to about
    -1,820 (t ~1040 s), and stays out of range (tape slipped or unwound).
    There is no 30 s constant run before the slip, so nothing is cut, and
    15,574 of 119,878 rows are out of range, failing the 1% rule.
  - Subject 22: the chest tape barely registers breathing (1-2 counts per
    10 s, against ~50 on the abdominal tape) and sits on 22,560-22,561 for
    long stretches. Its first 30 s constant run starts at t = 213 s, which
    leaves 21,308 values, below the 60,000 minimum. After the trial it also
    runs down from ~22,500 (t ~1034 s) to about -1,400 (t ~1038 s).
- Before the cut, 8 rows are dropped in total, across 7 emitted subjects
  (0-2 per subject).
- Realized: 76 of 80 subjects, 7,738,480 values, 15,476,960 bytes.
- Large jumps (>= 256 counts, e.g. tape slip or re-zero) are logged in
  `build.latest.log` and `filtered/<id>/ingest_stats.json`, not removed.

## Scripts

- `download.sh`: pinned SHA256SUMS.txt, LICENSE.txt (must be CC BY 4.0),
  README.txt, then the 80 raw CSVs pinned in `sources.tsv` (size + sha256 +
  header check), resumable with `curl -C -`, 4 workers. 371,669,843 bytes of
  CSV (+50,940 bytes of provenance files).
- `build.sh`: `scripts/peep_chest.py selftest`, then `build`. The selftest
  uses synthetic CSVs with padding, empty and corrupt frames, a 2,999-value
  constant block mid-file that must be kept, and a 3,500-value constant
  block that must be cut with everything after it. It also checks the
  exact 3,000 / 2,999 threshold.
- `verify.sh`: `scripts/verify_chest.py` re-derives every sample with an
  independent byte-level line splitter and its own truncation loop, and
  checks bytes, index (including the truncation fields), the emitted subject
  set, stray files and manifest totals.
- `discover.sh`: how `sources.tsv` was resolved (S3 listing + SHA256SUMS).

## Citation

Guy, E. F. S., Clifton, J. A., Caljé-van der Klei, T., Chen, R., Knopp, J.,
Moeller, K., & Chase, J. G. (2023). Respiratory dataset from PEEP study with
expiratory occlusion (version 1.0.0). PhysioNet.
https://doi.org/10.13026/d767-e709 . Plus the standard PhysioNet citation
(Goldberger et al., Circulation 101(23):e215-e220, 2000).
