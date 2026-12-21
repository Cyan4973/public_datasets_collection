# NREL Eagle HPC job wall-clock request and run time uint32 development

## Outcome

Accepted `nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32`. It is built from the complete NREL Eagle supercomputer Slurm job-accounting trace published on OEDI.

This is the first HPC batch-scheduler job-accounting family in the corpus, local or downstream. The nearest existing families are:
- Azure AKS pod lifetimes (`azure_aks_pod2026_lifetime_ms_u32`)
- Google Borg scheduler event timestamps (`google_clusterdata2011_task_events_time_us_u64`)
- TfL journey durations
- CICFlowMeter flow durations

None of them has a user-requested time-limit lattice or Slurm run-time accounting. Strict v2 measured the family as STRONG:
- `wallclock_req_s_u32`: nearest family at fdist 0.554; best_bf 44.4; top op `divide_by_gcd`.
- `run_time_s_u32`: nearest family at fdist 0.350 (gnomAD allele numbers, c_top3 0.146, not a clone); best_bf 3.41.

## Source and rights

- Source: OEDI submission 5860, "NREL Eagle supercomputer jobs" (D. Duplyakin and K. Menear, NREL, published 2023-02-28)
- File: `https://data.openei.org/files/5860/eagle_data.csv.bz2`
  - 115,605,724 bytes, Last-Modified 2023-06-13, ETag `6e400dc-5fe08360d9ea8`
  - SHA-256 `bbe92544cd1de97d000bd550adc2083848407f55b1ce23c77faa4f0c8325a456`, pinned in download.sh, verify.sh and the manifest
- Field documentation: `READ_ME.txt` defines `wallclock_req (seconds)` as "the user estimate of how long the job will run on Eagle" and `run_time (seconds)` as "the amount of time the job ran on Eagle".
- License: CC BY 4.0. The submission page's schema.org `Dataset` JSON-LD declares `"license": "https://creativecommons.org/licenses/by/4.0/"` for the dataset containing the file, and the page shows a CC BY 4.0 badge. `download.sh` re-checks this text on every run.
- Privacy: the publisher states the data "are sufficiently anonymized and do not include sensitive user or project data". The pseudonymized text columns (user, account, partition, name, work_dir, submit_line) are discarded.

## Shape and conversion

The source is one 18-column accounting table, one row per job or job-array task, ordered by submit time. A single pass splits it into one contiguous slice per calendar submit month (`submit_time[:7]`); the month transitions number 52, matching the 52 distinct months. Each slice gives one sample per series, with values in file order and unsorted. The per-job natural record is a single scalar, so a time window is the only viable sample unit. This follows the precedent of the accepted AKS 15-minute and Azure LLM per-day windows.

- Values are parsed with `Decimal`, required to be integers in [0, 2^32−1], and written as raw little-endian uint32. There is no rescaling or remapping.
- `wallclock_req_s_u32` keeps every row with a valid value, PENDING and RUNNING jobs included, because the request is fixed at submission. 107 blank cells are dropped and counted.
- `run_time_s_u32` keeps only final Slurm states (state's first token, so `CANCELLED by N` counts as CANCELLED). Excluded and counted per month:
  - 14,646 PENDING rows, which never started and carry run_time 0
  - 933 RUNNING rows, which hold a partial elapsed time at export
  - 2 FAILED rows with a blank `end_time`, whose ~639-day values are elapsed-to-snapshot artifacts
- The full file has 0 malformed rows, 0 bad submit times and 0 negative, non-integral or overflow values. No month falls below the 0.05 × median stub threshold.

## Accepted output

| series | samples | values | bytes | values/sample min / median / max |
|---|---|---|---|---|
| `wallclock_req_s_u32` | 52 | 11,030,270 | 44,121,080 | 28,098 / 193,994 / 519,053 |
| `run_time_s_u32` | 52 | 11,014,796 | 44,059,184 | 28,096 / 193,994 / 519,050 |

- Source rows: 11,030,377. Months: 2018-11 through 2023-02, all 52 kept.
- Primary totals: 104 samples, 22,045,066 values, 88,180,264 bytes.
- `wallclock_req`:
  - 36–191 distinct values per month, minimum 60 s, maximum 864,000 s (10 days) in every month except 2018-11, which has one 31,536,000 s request.
  - The month mode (14400 s or 172800 s in most months) covers 0.20–0.69 of a month.
- `run_time`:
  - 1,124–32,192 distinct values per month, with a 0 s mode in all months but 2018-11 (3 s) and 2019-04 (4 s).
  - TIMEOUT spikes near 864,0xx s; global maximum 1,123,230 s.
  - About 3.3% of values exceed 65,535.
- Aggregate SHA-256 of the samples concatenated in index order: `4d030b4fb7d975d7162e1d675cbbf3f3650e2c182d98daad570001e41aba5347`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge, exit 0. It is an independent re-derivation (bzip2 CLI, byte splitting, regex parsing, `struct '<I'`) that matches all 104 samples byte for byte and re-checks the index, ingest stats, month retention and manifest totals. The per-sample index sha256 values were recomputed and match.
- `build.sh` reads only the local `.data/downloads` CSV. `download.sh` is curl-only, has no credentials, and checks size, sha256, header, row count, span and license text.
- Bytes: decoded 2018-11, 2020-09, 2022-11 and 2023-02 for both series with `struct`.
  - Quantiles, top values and byte usage match the claimed quantities: a request lattice of 14400/172800/3600/600 s, and heavy-tailed run times with a 0 s mode and a 10-day TIMEOUT spike.
  - The first values of 2018-11 match the raw CSV rows.
- Full-file scans:
  - 0 quoted lines; the file is ordered by submit time.
  - 348,004 rows share a job_id but differ in timing. These are Slurm job-array tasks under one array id.
  - 105,510 rows are byte-identical to an earlier row. These are array tasks that start and end in the same second. For example, job 10944631 is a 1000-task array with only 15 distinct (start, end) pairs at about 185 s each, so these are natural records and not export duplication.
- Width: both quantities are native integer seconds that exceed u16 (25% of requests; run time up to 21 bits). u32 is the smallest standard width and nothing is widened.
- Rights: the JSON-LD `Dataset` license on the downloaded submission page is CC BY 4.0. The anonymization statement is present.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` find no HPC job-accounting family locally, in the registry, in the ledger or downstream (`transformer/source_data/le-u32` has none either).
  - `novelty.py --url` crashes on a malformed existing URL. A grep for `submissions/5860`, `files/5860` and `eagle_data` finds only this candidate.
- Strict v2: STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
