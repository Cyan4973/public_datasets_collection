# KuaiRand-1K standard-feed request timestamps int64 development

## Outcome

Accepted `kuairand_1k_feed_impression_time_ms_i64` from the KuaiRand-1K
interaction logs of the Kuaishou short-video app (Gao et al., CIKM 2022).

The recipe emits a single primary series, `kuairand_1k_feed_request_time_ms_i64`.
It is the native `time_ms` column (epoch milliseconds, official dtype int64)
of the two standard-feed logs. Each user's timeline is a monotone staircase:
- impressions served by one request batch share a stamp, giving runs of 1-13
  identical values;
- steps inside a session last seconds to minutes;
- gaps between sessions last hours to days.

The family is new content in the already-populated 64-bit event-timestamp
modality. That modality already holds cluster-scheduler, BGP, lightning,
cosmic-ray trigger and GPU-phase timestamps, plus downstream Binance ms
timestamps. Recommender interaction timestamps already exist at u32 in
`movielens_latest_small`. Nothing from KuaiRand or Kuaishou had been ingested
at any width.

## Source and rights

- Official dataset: <https://github.com/chongminggao/KuaiRand>. The data is
  hosted on Zenodo record 10439422, which returns HTTP 403 "unusual traffic"
  to this network.
- Bytes come from the Hugging Face mirror `numberbeat6/kuairand`, pinned to
  revision `b86438794b71ac3ebb95d96e167f52d22edccda7`:
  - `log_standard_4_08_to_4_21_1k.csv`: 373,670,312 B, sha256
    `355355897a84baa4df26b78b0271bb9a27b127a39cd7aa4a898cf86db0bc1810`
  - `log_standard_4_22_to_5_08_1k.csv`: 492,303,531 B, sha256
    `548daf771e54e2b73086cc8e7c6f56787d44421f5026c2100421810e47ae9dd4`
  - `log_random_4_22_to_5_08_1k.csv`: 3,086,015 B. It is counted only, as a
    fidelity check.
  - `LICENSE` and `README.md`.
- The mirror matches the official KuaiRand-1K README table exactly on four
  counts:
  - 11,713,045 standard ("15 policies") rows
  - 43,028 random-policy rows
  - 4,369,953 distinct standard videos
  - 7,388 distinct random videos
  - The log total of 828.8 MiB also matches the official "829MB logs".
- License: CC BY-SA 4.0.
  - The mirror LICENSE (sha256 `187442db…3ec7`) is byte-identical to the
    official GitHub LICENSE, "Attribution-ShareAlike 4.0 International".
  - The official README and kuairand.com both carry the CC BY-SA 4.0 badge
    for the dataset.
  - The manifest keeps the CIKM 2022 citation and the share-alike note.
- Privacy: user ids are anonymized and re-indexed 0-999. Only timestamps are
  emitted; no user features, video ids or engagement signals.

## Shape and conversion

- Natural record: one user's contiguous row block in one published
  standard-feed log file. Both files are sorted upstream by `user_id`, then by
  `time_ms`.
- 17 users have no rows in the 04-08..04-21 log. That gives 983 + 1,000 =
  1,983 samples.
- Each decimal `time_ms` is parsed to an int and written unchanged as
  little-endian int64.
- File row order is kept, including the batch-shared duplicate stamps. Only
  17.3% of values differ from the previous value.
- Nothing is sorted, deduplicated, delta-coded or dropped. No other column is
  emitted.
- The random-intervention log is excluded, because it comes from a different
  exposure policy.
- In each log, 2,240 / 2,352 rows carry stamps up to about 2 h before the
  window opens, while their `date` column already reads the window's first
  day. They are kept and counted.

## Accepted output

- Primary samples: 1,983
- Primary values: 11,713,045
- Primary bytes: 93,704,360
- Sample value counts: min 3, median 4,156, max 78,315
- Deciles of value count:
  - 10%: 908
  - 25%: 2,025
  - 75%: 7,461
  - 90%: 12,682
- Samples under 1,000 values: 218 (5 under 100)
- Value range: 1,649,340,003,236 .. 1,652,025,129,022 ms
- Constant samples: 0. Duplicate samples: 0.
- Aggregate SHA-256 over the samples concatenated in sorted path order:
  `1369e55540cfb0916b5df7c7c3fa17a841f58ded1820fa205049370502427ea3`
- Strict v2: OK.
  - Nearest family: `heasarc_swift_xrt_pc_cleaned_event_frame_time_f64`, at
    fdist 0.2826 and d_bf 1.05.
  - `binance_aggtrades_transact_time_ms_u64`: fdist 0.96.
  - Own figures: best_bf 13.83, top operation `zl.delta_int`, production gap
    -0.96%.
  - No fill or interleave warnings.

## Judge checks

- `gate.py` gave PASS with no warnings. I ran `verify.sh` myself and got
  `verify_ok`: an independent bytes line-splitter re-derivation, a
  byte/sha256/index comparison, the floors and the manifest totals.
- `build.sh` reads only local `.data/downloads` files. No script contains
  credentials.
- Bytes: I decoded 8 samples with `struct '<q'`, including the largest and
  smallest. All values fall within 2022-04-08..05-08 UTC+8, with no negative
  deltas. Runs of batch stamps match the CSV rows. The millisecond digits are
  well spread. int64 is the official dtype; epoch ms needs about 41 bits.
- Mirror fidelity: I counted rows, distinct users and distinct `video_id` in
  all three logs. All match the official table exactly.
- Rights: I fetched the official GitHub LICENSE and README, and kuairand.com.
  The LICENSE sha256 matches the mirror copy. Zenodo and the DataCite DOI
  lookup were unreachable or unregistered, so the license rests on the
  official repo and project site.
- Novelty: `novelty.py --terms` found no hits outside this candidate.
  `--url` crashes on an existing corpus URL with "Invalid IPv6 URL", so I
  grepped by hand for host and path: no hits. `--type` and `--instrument`
  found 0 matches. Labelled `new_content_same_modality` rather than the
  card's `new_quantity`.
- Homogeneity: one quantity, unit and tick. The 15 policy tabs interleave
  naturally within each user's timeline.
- Volume: the population is exhausted (all 1,000 users, both windows). The
  official 1K subset is the bounded version of the 27K logs, which would be
  about 2.6 GB at int64.
