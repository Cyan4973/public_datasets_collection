# google_pd1_nn_tuning_valid_ce_loss_f64

Validation learning curves of the **WMT15 de-en Transformer** workload in the
Google Research **PD1 Neural Net Tuning Dataset** (Wang, Dahl, Swersky, Lee,
Mariet, Nado, Gilmer, Snoek, Ghahramani; arXiv:2109.08215), stored as
little-endian IEEE-754 float64, **one trial per sample**. The networks were
trained with [init2winit](https://github.com/google/init2winit): a
6-encoder/6-decoder-layer Transformer at batch size 64, with Nesterov momentum
and a polynomial learning-rate schedule, all optimizer hyperparameters drawn
from a Halton sweep. Validation runs every 1,000 training steps.

## Source and license

- Bucket: `https://storage.googleapis.com/gresearch/pint/pd1/` (public,
  anonymous). The four `pd1_{matched,unmatched}_phase{0,1}_results.jsonl.gz`
  files total 244,316,569 bytes; sizes and GCS md5 are pinned in
  `download.sh`, and sha256 in the manifest. `pd1.tar.gz` duplicates them
  and is not fetched.
- The download keeps all four files even though only WMT trials are emitted.
  Every file contains WMT trials, and no per-workload object is published.
- License: CC BY 4.0. `README.txt` says: *"The data is licensed under the
  CC-BY 4.0 license. Please see the included LICENSE file."* `LICENSE` is the
  Attribution 4.0 International legal code. `download.sh` fetches both files
  and checks the grant.

## Series (both primary, float64)

| series | source field | regime |
|---|---|---|
| `valid_ce_loss_f64` | `valid/ce_loss` | Continuous per-token cross-entropy curves. Range 1.679 to 3,853.15; a single near-divergent value is above 11, and every other value is at most 10.37. |
| `valid_error_rate_f64` | `valid/error_rate` | Token error rate = integer error count k / N, with N = `valid/denominator` = 85,970 for every evaluation. Values sit on the k/85970 rational lattice. Range 0.339 to 1.0. |

All values are pandas 10-decimal JSON numbers parsed with `json.loads`. In the
realized output only 19 of the 2.59M ce_loss values and 16 of the 2.59M
error_rate values are float32-exact, so float64 is the faithful width. These
fields are excluded:

- `learning_rate`: about 92% float32-consistent, so a width mirror.
- `train/*` and `train_cost`: siblings of the validation curves.
- `test/*`: null for WMT.
- `best_*` and `effective_lr`: per-trial scalars.

## Sample boundary and scope (natural record)

The source README defines the record: *"Each row corresponds to training a
specific model on a specific dataset with one particular setting of the
hyperparameters (a.k.a. a 'trial'). The 'trial_dir' column should uniquely
identify the trial."* Each sample here is therefore exactly one JSONL row (one
`trial_dir`, one training run), with evaluations in logged `global_step`
order. Trials are never concatenated.

Only the WMT15 de-en Transformer workload is collected (`study_group` prefix
`wmt15_de_en_xfmr`, `hps.batch_size` 64). It is the only PD1 workload whose
trials clear the 1,000-value median floor: completed WMT trials hold 1,414
evaluations. Every other workload has far shorter trials. Across all workloads
the median is 36 evaluations; UniRef50 has 22, LM1B 38, CIFAR/SVHN/MNIST 5 to
53, and ImageNet ResNet-50 126 to 501. Those workloads are dropped, not
grouped, under rule 8.

The 51 diverged WMT trials whose curves stop early (6 to 290 evaluations) are
kept as samples. They are natural records and do not move the median.

Sample order and names: fixed file order (matched_phase0, matched_phase1,
unmatched_phase0, unmatched_phase1), then published row order.
`<file_tag>__r<row_number_in_file>__<slug(trial_dir)>.bin`, with uniqueness
asserted. A trial has the same name under both series directories.

## Missing values and exclusions

- Duplicate `trial_dir` rows are skipped (the first one wins); none exist.
- Diverged trials with an all-`null` curve contribute nothing (941 WMT
  trials).
- `null`, NaN and ±Infinity list elements would be dropped and counted. None
  occur in the WMT scope. A bare scalar would be a one-element curve.
- All finite values are kept, including the near-divergent 3,853 spike.
  Nothing is clipped or imputed.
- Degeneracy rule, the same in build and verify: a trial is excluded if
  either curve is constant or has fewer distinct values than
  `min(50, value_count // 2)`. This excludes **9 completed but stalled
  trials**: their error rate is stuck near 0.925, with only 5 to 36 distinct
  lattice values over 1,414 evaluations. They are excluded from both series,
  so the two series stay paired trial for trial. They are listed in
  `ingest_stats.json`.

## Scripts

- `download.sh` uses curl with `-C -` and stall-based limits, and checks size,
  md5, gzip integrity, the JSON schema of the first rows, and the license
  text.
- `build.sh` runs `scripts/pd1_build.py`. It streams with `gzip` and reads the
  JSON one row at a time. It writes
  `samples/<id>/<series>/<trial>.bin` and `index/<id>/samples.jsonl`. Each
  index row carries `trial_dir`, status, source file and row, study_group,
  study_dir, `hps_batch_size`, first and last `global_step`, value_count,
  min/max from the stored float64, and sha256. It also writes
  `filtered/<id>/ingest_stats.json`, which holds the per-file counts, status
  counts, the trial-length distribution, the duplicate-curve count, the k/N
  lattice check and the excluded trials.
- `verify.sh` runs `scripts/pd1_verify.py`, an independent re-parse that uses
  its own filter and naming. For each sample it recomputes the byte stream
  (sha256 and count) and the distinct count. It checks series pairing, that
  no curve is duplicated, the index, the manifest totals and the median
  floor. It rejects degenerate samples, negative cross-entropy and error
  rates outside [0, 1].

## Realized scope (build of 2026-12-22)

- Read 49,292 unique trials across all workloads, with no duplicate
  `trial_dir`. 2,833 of them are WMT trials (2,183 in unmatched_phase1, 400
  in matched_phase1, 155 in unmatched_phase0, 95 in matched_phase0).
  - 941 diverged trials have null curves.
  - 9 stalled trials are excluded as degenerate.
  - **1,883 trials are emitted**: 1,832 done and 51 diverged.
- Trial length:
  - all 1,832 emitted done trials hold exactly 1,414 evaluations
    (`global_step` 1,000 to 1,413,436);
  - the diverged trials hold 6 to 290;
  - median 1,414.
- `valid_ce_loss_f64`: 1,883 samples, 2,594,352 values, 20,754,816 bytes.
  - 2,580,581 distinct values.
  - lzma (preset 6) about 2.27x on the concatenation.
- `valid_error_rate_f64`: 1,883 samples, 2,594,352 values, 20,754,816 bytes.
  - 50,960 distinct values.
  - lzma about 5.31x.
  - The k/N lattice check (`error_rate × 85,970` is an integer) passed for
    all 2,607,078 finite WMT evaluations checked, with 0 failures.
- Duplicate curves: 0 in either series.
