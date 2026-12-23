# Google PD1 WMT Transformer validation learning curves float64 development

## Outcome

Accepted `google_pd1_nn_tuning_valid_ce_loss_f64` from the Google Research PD1 Neural Net Tuning Dataset (Wang, Dahl, Swersky et al., arXiv:2109.08215). The networks were trained with the init2winit pipeline. This is the first local family of neural-network training learning curves: per-evaluation validation metrics of real training runs under sampled optimizer hyperparameters.

The first build used one hyperparameter-optimization study per sample, which concatenated 85 to 2,407 independent trials. The cycle-1 judge returned it for repair under hard rule 8. The accepted recipe emits one trial per sample, which is the record the source README defines ("Each row corresponds to training a specific model on a specific dataset with one particular setting of the hyperparameters (a.k.a. a 'trial')"). Scope is limited to the WMT15 de-en Transformer workload, the only PD1 workload whose trials clear the 1,000-value median floor.

## Source and rights

- Source: public anonymous GCS bucket `gs://gresearch/pint/pd1/` (`https://storage.googleapis.com/gresearch/pint/pd1/`)
- Data objects (GCS generation 2021-12-13), all pinned by size, GCS md5 and sha256:
  - `pd1_matched_phase0_results.jsonl.gz`: 10,275,737 B
  - `pd1_matched_phase1_results.jsonl.gz`: 39,950,099 B
  - `pd1_unmatched_phase0_results.jsonl.gz`: 14,839,759 B
  - `pd1_unmatched_phase1_results.jsonl.gz`: 179,250,974 B
  - Total: 244,316,569 B
- `pd1.tar.gz` duplicates the four files and is not fetched.
- License: CC BY 4.0. The bucket `README.txt` (5,378 B) says "The data is licensed under the CC-BY 4.0 license. Please see the included LICENSE file." `LICENSE` (18,657 B) is the Attribution 4.0 International legal code. `download.sh` fetches both and checks the grant text.
- Citation: arXiv:2109.08215.

## Shape and conversion

- One sample is one JSONL row: one `trial_dir`, one training run, with evaluations in logged `global_step` order (every 1,000 steps).
- Two primary float64 series share the same sample names, so they stay paired trial for trial:
  - `valid_ce_loss_f64` holds `valid/ce_loss`, the per-token validation cross-entropy in nats.
  - `valid_error_rate_f64` holds `valid/error_rate`, the token error rate. It equals k / 85,970, where 85,970 is `valid/denominator` for every evaluation.
- Values are pandas 10-decimal JSON numbers. Each is parsed once by `json.loads` and packed little-endian `<d`.
- The workload is fixed: study_group `wmt15_de_en_xfmr,translate_wmt,xformer_translate,xformer,64`, batch size 64 (asserted), a 6+6-layer Transformer (emb 512, 8 heads, vocab 32,000, dropout 0.1, label smoothing 0.1), Nesterov momentum and a polynomial learning-rate schedule. The hyperparameters come from Halton samples.
- Excluded fields: `learning_rate` (a float32 mirror), `train/*` and `train_cost` (siblings), `test/*` (null for WMT), and per-trial `best_*` and `effective_lr` scalars.
- Other workloads are dropped rather than grouped under rule 8. The all-workload median trial is 36 evaluations; UniRef50 has 22, LM1B 38, and ImageNet ResNet-50 126 to 501.
- Missing values:
  - 941 diverged WMT trials have all-null curves and contribute nothing.
  - No null, NaN or Infinity elements occur in scope.
  - All finite values are kept, including a 3,853 near-divergence spike.
- Degeneracy rule, the same in build and verify: a trial is excluded if a curve is constant or has fewer distinct values than min(50, n // 2). This excludes 9 completed but stalled trials whose error rate stays near 0.925, with 5 to 36 distinct values over 1,414 evaluations. They are dropped from both series and listed in `ingest_stats.json`.

## Accepted output

- Unique trials read, all workloads: 49,292 (0 duplicate `trial_dir`)
- WMT trials: 2,833 (95 matched_phase0, 400 matched_phase1, 155 unmatched_phase0, 2,183 unmatched_phase1)
- Emitted trials: 1,883, of which:
  - 1,832 done, each with exactly 1,414 evaluations (global_step 1,000 to 1,413,436)
  - 51 diverged, with 6 to 290 evaluations
- `valid_ce_loss_f64`:
  - 1,883 samples, 2,594,352 values, 20,754,816 B
  - 2,580,581 distinct values; range 1.6793031738 to 3,853.1537280447; median value 4.761
  - Strict v2: best_bf 1.638
- `valid_error_rate_f64`:
  - 1,883 samples, 2,594,352 values, 20,754,816 B
  - 50,960 distinct values; range 0.3390252414 to 1.0
  - k/85970 lattice check: 2,607,078 evaluations, 0 failures
  - Strict v2: best_bf 5.930
- Totals: 3,766 primary samples, 5,188,704 values, 41,509,632 B
- Median sample: 1,414 values. Minimum: 6. Maximum: 1,414.
- Duplicate curves: 0 in either series.
- Strict v2 verdict: OK.
  - ce_loss: nearest fdist 0.260, to the openmc FENDL elastic cross-section family.
  - error_rate: nearest fdist 0.191, to FORGE drilling annular pressure.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/google_pd1_nn_tuning_valid_ce_loss_f64` passes with no warnings.
- **Reproducibility:** I re-ran `bash verify.sh` (verify ok: 1,883 emitted trials, 9 degenerate excluded). It re-parses the sources independently and checks per-sample sha256, counts, distinct counts, pairing and manifest totals. `build.sh` reads only `.data/downloads`.
- **Bytes:**
  - I decoded random samples with `struct`. Initial losses reach about ln(32000) = 10.37 nats, the uniform-softmax loss, and decay to plateaus of 1.68 to 7.3.
  - Error-rate values times 85,970 are within 4.3e-6 of an integer.
  - Float32 round-trip consistency is 0.037% for ce_loss and 0.233% for error_rate, so the width is honest f64.
  - Per-sample mode share is at most 0.167 for ce_loss. Only 2 error-rate samples (stalled plateaus) exceed 0.5.
- **Near-duplicates:**
  - First 50 values rounded to 3 dp: 0 groups.
  - 95 matched_phase0 hyperparameter points were re-run in matched_phase1, and both runs are emitted for 69 of them. These are independent runs: `hps.rng_seed` is -1 everywhere, no exact ce value is shared, and the median mean-abs difference is 0.0068 nats. The source README says the phases are safe to combine, so these count as natural records, not copies.
- **Rights:** I read `README.txt` and the `LICENSE` header from the pinned downloads.
- **Novelty:**
  - Term search on pd1_, init2winit, gresearch/pint, learning curve and loss-curve terms: no matches outside this candidate.
  - Manual grep of accepted manifests for the host and pipeline: none (`novelty.py --url` crashes on a stored IPv6-like URL).
  - type, instrument and archive queries: 0 matches each.
  - Downstream directories contain no ML learning-curve family.
