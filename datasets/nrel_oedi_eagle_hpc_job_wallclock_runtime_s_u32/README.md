# nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32

Per-job Slurm accounting values from NREL's **Eagle** supercomputer: the
user-requested wall-clock limit and the measured run time, in integer
seconds, stored as uint32 LE. The source is 11M+ jobs submitted between
Nov 2018 and Feb 2023, published on the Open Energy Data Initiative (OEDI).

- Source: <https://data.openei.org/submissions/5860> ("NREL Eagle
  supercomputer jobs", Dmitry Duplyakin and Kevin Menear, NREL, published 2023-02-28)
- File: `eagle_data.csv.bz2`, 115,605,724 bytes, Last-Modified 2023-06-13,
  ETag `6e400dc-5fe08360d9ea8`. The publisher gives no checksum, so the sha256
  `bbe92544cd1de97d000bd550adc2083848407f55b1ce23c77faa4f0c8325a456` was pinned from the first fetch (2026-12-20).
- License: CC BY 4.0. The submission page JSON-LD has `"license":
  "https://creativecommons.org/licenses/by/4.0/"` and the page shows a CC BY 4.0
  badge. The OEDI `data.json` catalog entry agrees. The publisher states that "The data are
  sufficiently anonymized and do not include sensitive user or project data."
- Fields: `READ_ME.txt` gives "wallclock_req (seconds): the user estimate of
  how long the job will run on Eagle" and "run_time (seconds): the amount of time
  the job ran on Eagle".

## What is emitted

There are two primary series. They come from different generation processes, so they are not symmetric siblings:

| series | value | rows kept |
|---|---|---|
| `wallclock_req_s_u32` | requested time limit (s): a round-number lattice (48 h, 4 h, 24 h, 1 h, ...), with about 25% above 65,535 s and a per-month maximum of 10 days (one 365-day request in 2018-11) | every job with a valid value |
| `run_time_s_u32` | measured elapsed time (s): heavy-tailed, with mass at 0-4 s and TIMEOUT spikes near the requested limits | jobs in a final Slurm state with an `end_time` |

- **Sample** = all jobs whose `submit_time` falls in one calendar month
  (`submit_time[:7]`), in source-file (roughly `job_id`) order, not sorted.
  The source is one accounting table and has no finer file boundary. Month
  windows are the same kind of time partition as the per-year or per-extract
  partitions in accepted tabular recipes. Each series gets one file per month:
  `samples/<id>/<series>/YYYY-MM.u32`.
- The trace edges are partial months. Probes show the data starts on 2018-11-14 and ends on
  2023-02-21. Any month with fewer than 0.05 × the median month row count is
  dropped for both series and recorded in `ingest_stats.json` (`dropped_months`).
  This guard targets true stubs only. An earlier 0.25 × median threshold also dropped complete
  low-activity months (2018-12 to 2019-04, 28k-47k jobs each), so it was lowered.
  In the realized build all 52 months, 2018-11 through 2023-02, are kept. The smallest is
  2018-12 with 28,098 rows, against a median of 193,994.

## Missing values and filtering

- Each series is filtered independently.
- `wallclock_req` is kept for every row, including PENDING and RUNNING rows,
  because the request is fixed at submission.
- `run_time` is kept only for final states (COMPLETED, FAILED, CANCELLED,
  TIMEOUT, OUT_OF_MEMORY, NODE_FAIL, PREEMPTED, BOOT_FAIL, DEADLINE). Only the
  first token of the state is compared, so `CANCELLED by N` counts as CANCELLED.
  - Probes of the 2023 block show that RUNNING rows carry a partial elapsed time and a blank
    `end_time`. PENDING rows have a blank `start_time` and `run_time` 0.0. Both are excluded
    and counted as `state_RUNNING` and `state_PENDING`.
  - A final-state row with a blank `end_time` is excluded from run_time and counted as
    `no_end_time`. Exactly 2 rows match, both ~639-day artifacts (see below).
  - A 0 s run time on a finished job (mostly CANCELLED) is kept as published.
- Blank, non-finite, negative, non-integral or > 2^32-1 values are counted per month in the
  index `skipped` field. They are never dropped silently. Unparseable text is fatal.
- More than 1e-5 malformed rows (wrong field count) is fatal.
- Full-build evidence covers all 11,030,377 rows and the 2026-12-20 build. There are 0 malformed
  rows and 0 bad submit times. Every numeric value is integral and in range: there are 0
  negative, 0 non-integral and 0 overflow values. The only skips are:
  - 107 blank `wallclock_req` values
  - 14,646 PENDING and 933 RUNNING run_time rows
  - 2 `no_end_time` run_time rows. These are FAILED jobs 520159 and 521837, submitted
    2018-12-17/18. Their `end_time` is blank and their run_time is 55,193,652 s and 55,093,919 s
    (about 639 days), far beyond Eagle's 10-day limit. That is elapsed time to some later
    snapshot, not a measured completion. They are the only final-state rows in the whole file
    with a blank `end_time`.
- The per-month `wallclock_req` mode fraction ranges from 0.20 to 0.69, with a maximum of 0.69
  in 2023-01 (14,400 s). The per-month `run_time` mode (0 s, except 3 s in 2018-11) fraction
  ranges from 0.02 to 0.49, with a maximum in 2022-11.

## Realized output

| series | samples | values | bytes | values per month (min / median / max) |
|---|---|---|---|---|
| `wallclock_req_s_u32` | 52 | 11,030,270 | 44,121,080 | 28,098 / 193,994 / 519,053 |
| `run_time_s_u32` | 52 | 11,014,796 | 44,059,184 | 28,096 / 193,994 / 519,050 |

That is 104 samples and 88,180,264 primary bytes covering 2018-11 to 2023-02, with no months dropped.

- `wallclock_req` has 36-191 distinct values per month and a minimum of 60 s. The maximum is
  864,000 s (10 d) in every month except 2018-11, which has a 31,536,000 s (365 d) request.
  About 25% of the values exceed 65,535.
- `run_time` has 1,124-32,192 distinct values per month. Its per-month maximum is about
  864,0xx s, from TIMEOUT jobs just past the 10-day limit. The global maximum is 1,123,230 s,
  in 2022-03. About 3.3% of the values exceed 65,535.
- The 2018-11 edge month (from the 14th) and the early 2019 months are low-activity. They are
  smaller but complete, and they are kept.

## Not emitted

- `job_id` is a sequential identifier.
- `nodes_req`, `processors_req` and `gpus_req` are small counts in the u16 range.
- `mem_req` is mostly 0.
- The timestamps are not emitted.
- The pseudonymized text columns (`user`, `account`, `partition`, `name`, `work_dir`,
  `submit_line`) and `qos` are not emitted.

## Pipeline

- `download.sh`: curl only. It content-checks the submission page (CC BY 4.0
  JSON-LD, title, anonymization statement, file link) and `READ_ME.txt`
  (units). It fetches the CSV resumably (`-C -`, stall limits, no `--max-time`) and
  checks the size and the pinned sha256. It then decodes the full bzip2 stream and
  checks the exact header, at least 11M rows, and a 2018-11..2023-02 submit span.
- `build.sh` → `scripts/build_eagle.py`: a single stream pass with `bz2` and `csv.reader`, and
  `Decimal` parsing. It writes the samples, `index/<id>/samples.jsonl` (with min, max, distinct,
  mode, values above u16, skipped counts and sha256, all from the stored u32) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` → `scripts/verify_eagle.py`: an independent re-derivation using the `bzip2 -dc`
  CLI (falling back to `bz2.BZ2Decompressor`), byte splitting, regex/float parsing
  and `struct '<I'`. It requires byte equality and re-checks the index, month retention,
  ingest stats, manifest totals, degeneracy and stray files.

Both parsers were self-tested on a synthetic bzip2 CSV with blanks, negatives,
non-integral, overflow, `1e3`, `-0.0`, quoted commas, a blank line, PENDING,
RUNNING, `CANCELLED by N` and a tiny stub month. The outputs were byte-identical, and a flipped
byte was detected.

## Risks

- `run_time_s` could be a Strict v2 neighbour of the other duration families
  (AKS pod lifetime ms, TfL journey ms). `gate.py` passed with no redundancy or sibling flags.
  The fallback would be to keep `wallclock_req_s` alone.
- Only about 3.3% of `run_time` values exceed u16. The tail needs up to 21 bits, and the
  values are native integer seconds with no widening.
