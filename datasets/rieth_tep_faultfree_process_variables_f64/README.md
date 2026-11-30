# Tennessee Eastman Process fault-free simulation runs (float64)

Source: Rieth, Amsel, Tran, Cook (2017), *Additional Tennessee Eastman Process
Simulation Data for Anomaly Detection Evaluation*, Harvard Dataverse
[doi:10.7910/DVN/6C3JR1](https://doi.org/10.7910/DVN/6C3JR1), version 1.0
(released 2017-07-06). Terms of use: public-domain dedication (quoted in
`manifest.toml`; `download.sh` re-checks the sentence in the live metadata).

## What is collected

The deposit simulates the revised Tennessee Eastman chemical plant model
(Bathelt, Ricker and Jelali's revision of Downs and Vogel). Each simulation
run uses an independent random seed. The plant logs 52 variables every
3 minutes:

- `xmeas_1..41`: measured variables (feed flows, reactor pressure, levels,
  temperatures, compressor work, analyser mole-% compositions)
- `xmv_1..11`: manipulated variables (valve positions and flows)

Only the two fault-free files are used (24.7 MB and 47.3 MB). The two Faulty
files (0.49 GB and 0.84 GB, 20 fault classes) are never fetched: they hold
different process regimes.

| series | file | runs | steps per run | sample bytes | total bytes |
|---|---|---|---|---|---|
| `tep_faultfree_training_run_f64` | TEP_FaultFree_Training.RData | 500 | 500 (25 h) | 208,000 | 104,000,000 |
| `tep_faultfree_testing_run_f64` | TEP_FaultFree_Testing.RData | 500 | 960 (48 h) | 399,360 | 199,680,000 |

The two series come from the same simulator, operating mode, variable set and
sampling interval. They differ only in run length and in the published file.
They are kept as two series so each series has a single sample shape.

## Sample layout

One sample is one complete simulation run, written as a channel-major
little-endian float64 matrix of 52 × N: `sample[v*N + t]` is variable `v`
(source column order, `xmeas_1..41` then `xmv_1..11`) at step `t`
(`sample` = t+1). Channel-major order matches the column-oriented source
(an R data.frame stores each variable contiguously). The bookkeeping columns
`faultNumber`, `simulationRun` and `sample` are not emitted.

Values are the source R doubles, kept bit-exact (byte reversal only). The
simulator wrote them with about 5 significant decimal digits (e.g. `0.25038`,
`3674.0`, `9.4264`). Realized distinct counts per variable (whole
file) range from 18 (`xmeas_9`, the tightly controlled reactor temperature,
120.31-120.49 deg C) to 45,149 (`xmeas_37`, testing); every one of the 11
`xmv` columns has between 3,175 and 18,760 distinct values, so none is
constant. `ingest_stats.json` records the per-variable distinct counts,
minimum and maximum for each split. As a rough compressibility reference, one
399,360-byte testing run compresses to about 116 KB with `zstd -19` and 89 KB
with `xz -9`.

## Decode

`scripts/rxdr.py` is a pure-stdlib reader for R XDR serialization. It
handles NILVALUE, SYMSXP, LISTSXP, CHARSXP, LGLSXP, INTSXP, REALSXP, STRSXP,
VECSXP, REFSXP, attribute pairlists and long lengths. Column types vary
between the files: `faultNumber` is REALSXP in training and INTSXP in
testing, `sample` is INTSXP, and `simulationRun` is REALSXP. The builder
accepts either type for bookkeeping columns (integral values only) and
requires REALSXP for all 52 variables. `tep.py selftest` round-trips a
hand-built XDR data.frame with interleaved, shuffled rows, and checks NA_real
detection and truncation errors. Both `build.sh` and `verify.sh` run the
self-test first.

## Run

```bash
bash staging/rieth_tep_faultfree_process_variables_f64/download.sh   # ~72 MB
bash staging/rieth_tep_faultfree_process_variables_f64/build.sh
bash staging/rieth_tep_faultfree_process_variables_f64/verify.sh
```

Logs go to `.data/logs/rieth_tep_faultfree_process_variables_f64/`.

## Caveats

- This is simulation output, not plant measurement.
- The decimal rounding means that each 64-bit word carries far fewer than
  53 significant bits. This is the native published representation; the
  recipe does not re-encode it.
- The TEP models normally fix some manipulated variables (the original
  model's agitator speed `xmv_12` is absent here). Before the first build,
  only `xmeas_1..7` had been inspected. Build fails if any variable is
  constant across every run of a file, and the per-variable distinct counts
  are logged.
