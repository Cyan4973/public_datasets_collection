# PhysioNet PEEP study chest-circumference tape encoder counts (uint16): development report

## Outcome

`physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16` is accepted after one repair cycle.

The family is the raw quadrature-encoder position of the University of Canterbury open-hardware dynamic circumference tape worn around the thorax. It was logged at about 100 Hz while 80 adults breathed on CPAP through a PEEP staircase from 4 to 12 cmH2O with expiratory occlusions.

Nothing at 16 bits in the local corpus is close to it:
- The nearest respiratory material is the BIDMC impedance-pneumography RESP waveform (int16 ADC voltages).
- The nearest encoder material is angles in radians at f32/f64.
- Strict v2 rates it OK (nearest fdist 0.394).

Novelty kind: new quantity.

The first build was sent back to repair. The acquisition program logs a fixed `timeLength = 1200` s window that outlasts the trial (about 1008 s). As a result, 14.4% of the emitted values were post-trial frozen tape, and they were documented as breathing. The repair cuts each recording where that idle tail starts.

## Source and rights

- Source: PhysioNet `respiratory-dataset` 1.0.0, "Respiratory dataset from PEEP study with expiratory occlusion" (Guy et al., 2023), DOI 10.13026/d767-e709.
- Location: the anonymous PhysioNet open-data S3 bucket.
- Files: the 80 `PQ_rawData/Subject{N}_raw.csv`, 371,669,843 bytes. Each is pinned in `sources.tsv` (sha256 97fc5fc5...) by size and by the publisher's `SHA256SUMS.txt` sha256 (6f31eb21...).
- License: CC BY 4.0. `LICENSE.txt` (sha256 9a78e7f2..., listed in SHA256SUMS.txt) is the full Creative Commons Attribution 4.0 International Public License text. The project's access policy is Open, with no credentialing.
- Privacy: subjects are de-identified by number. `subject-info.csv` (demographics) is not downloaded.

## Shape and conversion

- Natural record: one subject's trial recording. A sample is that file's `Chest circumference` column (README.txt: `'Chest_counts'`) in row order.
- Values: the native integers sent by the Arduino, unchanged, packed as little-endian uint16. Range 19,172..35,546, so the upper byte is in use.
- Row policy:
  1. Remove the trailing MATLAB `zeros()` preallocation block. These rows have time < 0 and all sensors 0, because of `time = t - t(1)`.
  2. Keep rows whose chest count is in 1..65535. 8 rows are dropped before the cut, across 7 subjects.
  3. Cut the series at the start of the first run of 3,000 or more identical consecutive kept counts (30 s), which is the post-trial idle tail. 75 of 76 emitted subjects are cut, removing 1,306,517 values.
- Keep rule: at least 60,000 values, at least 20 distinct values, mode share below 0.90, and dropped rows at most 1% of the rows before the cut.
- Excluded subjects:
  - 43 and 44: the tape is not reporting.
  - 21: the tape slipped below 0 after the trial.
  - 22: the tape barely registers breathing; its first 30 s constant run comes at 213 s.
- Not emitted:
  - abdominal tape: a statistically identical sibling;
  - pressure ADC channels: a different regime;
  - mm-converted CSVs, EIT data and processed data.

## Accepted output

- Source files validated: 80
- Subjects emitted: 76 (excluded: 21, 22, 43, 44)
- Primary samples: 76
- Primary values: 7,738,480
- Primary bytes: 15,476,960
- Minimum sample: 92,554 values (Subject 27, trial ends at 925.3 s)
- Median sample: 101,237.5 values
- Maximum sample: 110,012 values (Subject 5, trial runs to 1099.9 s)
- Global value range: 19,172..35,546
- Zero-delta share per sample: 36.0-98.2%
- Mode share per sample: at most 5.01%
- Distinct values per sample: 164-1,610
- Aggregate decoded SHA-256 of the samples in index order: `fcfa9dd2b642d8ccf6356874939dac9fa47f99c561f1b7b884d7c640210c80b0`
- Strict v2: OK. best_bf 11.57 (`zl.range_pack`), gap_pct +1.71. Nearest is `tr_ood:gage_height_centift_i16` (fdist 0.394, d_bf 0.13, c_top3 0.24). No redundant series, sibling clones, fill warnings or interleave warnings.

Known residuals:
- Subject 42's file ends 28 s after its trial, so its sample ends in a 2,801-value frozen block. This is documented.
- Subject 53 keeps about 63 s of near-frozen post-trial tape (1015-1078 s), because no single run there reaches 3,000.
- Together these are about 0.12% of all values.
- Documentation nits: the padding minimum is 112 rows (Subject 31), not the 117 stated. The README's "Probes" line about Subject 33's dropped frames describes the build before truncation.

## Judge checks

- `gate.py`: PASS, with no warnings.
- `verify.sh`: run by me, verify ok. It confirms 76 samples, 7,738,480 values and 15,476,960 bytes. It reports untruncated_subjects=[42], truncated_values=1,306,517, and a cut window of 925.3-1099.9 s.
- Decoded samples: I decoded all 76 `.bin` files with `struct '<H'`. Counts, sizes and min/max match the index. I computed per-sample distinct values, zero-delta share, mode share, longest and tail constant runs, and largest step.
- Breathing traces: decimated traces show real breathing cycles in Subjects 1, 28 and 71.
- Raw CSV windows: I read the raw CSV windows (gauge pressure, inspiratory pressure, chest, abdomen) around the cut for Subjects 5, 42, 53, 58, 62 and 78.
  - The cuts match the flow channel going to baseline.
  - Subject 5's late cut is a genuinely longer trial.
  - Subject 62's apparent post-flow region is live breathing with a low gauge swing.
- Post-trial residual: a scan of all subjects puts at most about 0.4% of values after the flow quiets, and about 0.12% in flat runs.
- Acquisition script: I fetched `Code/DataCollection_30MAR23.m` (5,256 B) from the bucket. It confirms `timeLength = 1200`, the `zeros(dataLength,1)` preallocation, `time = t - t(1)`, `Chest_counts(i) = out(4)` and the 4x1024 counts per revolution.
- Rights: I read the local LICENSE.txt (CC BY 4.0) and README.txt (column docs). A grep of the scripts found no credentials.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` find no match.
  - `--url` crashes on an existing recipe URL containing `[`, a known tool bug. A manual grep of `datasets/`, `staging/` manifests, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` finds no other use of the source slug.
  - `--vocabulary` lists only distinct respiratory types and encoder types at other widths.
