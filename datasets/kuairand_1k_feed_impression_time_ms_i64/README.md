# KuaiRand-1K standard-feed request timestamps (time_ms, int64)

Per-impression recommendation-request timestamps from the KuaiRand-1K logs of
the Kuaishou short-video app (Gao et al., CIKM 2022, CC BY-SA 4.0). There is
one little-endian int64 sample per user per published log window.

## Source

- Official: <https://github.com/chongminggao/KuaiRand>. The data lives at
  Zenodo record 10439422, which returns HTTP 403 ("unusual traffic") to this
  network.
- Bytes come from the Hugging Face mirror `numberbeat6/kuairand`, pinned to
  revision `b86438794b71ac3ebb95d96e167f52d22edccda7`:
  - `log_standard_4_08_to_4_21_1k.csv`: 373,670,312 B, LFS sha256 `355355897a…1810`
  - `log_standard_4_22_to_5_08_1k.csv`: 492,303,531 B, LFS sha256 `548daf771e…dd4`
  - `log_random_4_22_to_5_08_1k.csv`: 3,086,015 B, git blob sha1 `1fddc8bc…`.
    Only its row count is used.
  - `LICENSE` and `README.md`, both byte-identical to or the same as the
    official repository files.
- Cross-checks against the official README:
  - The three log files total 869,059,858 B = 828.8 MiB, which matches the
    official "KuaiRand-1K (829MB logs …)".
  - The per-file labels 368MB / 481MB do not match either MB convention. The
    README also gives 368MB for the unrelated `video_features_basic_1k.csv`,
    so these labels look approximate or copy-pasted.
  - The real integrity gate is the row count from the official README table.
    KuaiRand-1K lists 11,713,045 interactions under "15 policies" and 43,028
    under "Random policy". The two standard logs hold 5,055,984 + 6,657,061 =
    11,713,045 rows and the random log holds 43,028. Build and verify assert
    both numbers exactly.

## License

CC BY-SA 4.0. The official repository has the badge and its LICENSE opens with
"Attribution-ShareAlike 4.0 International". The mirror ships the same LICENSE
(sha256 `187442db…3ec7`). Cite:

> Chongming Gao, Shijun Li, Yuan Zhang, Jiawei Chen, Biao Li, Wenqiang Lei,
> Peng Jiang, Xiangnan He. KuaiRand: An Unbiased Sequential Recommendation
> Dataset with Randomly Exposed Videos. CIKM 2022. doi:10.1145/3511808.3557624

## Output

- Series `kuairand_1k_feed_request_time_ms_i64`: the `time_ms` column, int64
  epoch milliseconds, stored unchanged.
- Each sample is one user's contiguous row block in one standard log file,
  file `<window>_user<NNNN>.bin` with windows `w0408_0421` and `w0422_0508`.
  Realized output: 1,983 samples (983 users in the first log, 1,000 in the
  second), 11,713,045 values, 93,704,360 bytes. Values per sample: min 3,
  median 4,156, max 78,315. 218 samples have fewer than 1,000 values and are
  kept. Concatenating each user across both windows would give 1,000 samples
  with median 8,328 (35 under 1,000). The per-window split was chosen because
  it follows the published file boundaries.
- Request batches share a stamp: only 17.3% of values differ from the
  previous value in their sample.
- File row order is kept, including the runs of identical stamps shared by one
  request batch. Nothing is sorted, deduplicated or delta-coded, and no user is
  dropped.
- Excluded:
  - the random-exposure log, which comes from a different exposure policy
  - every other column. Calendar decompositions (`date`, `hourmin`) are
    proxies, and `play_time_ms` / `duration_ms` belong to other quantities
    that fit 32 bits.

## Checks

`build.sh` asserts:

- the 19-column header and 19 integer fields per row
- `user_id` in 0..999 and the per-file `date` range
- `time_ms` within 2022-04-07..2022-05-09 UTC+8, and within the file window
  ±1 day. In each log, 2,240 / 2,352 rows carry stamps up to about 2 h before
  their window opens, while their `date`/`hourmin` already read the window's
  first day at 0. They are kept and counted (`rows_outside_utc8_window`).
- one contiguous block per user per file
- non-decreasing `time_ms` within each block
- standard rows = 11,713,045 and random rows = 43,028 (official table)

It also writes `filtered/<id>/ingest_stats.json`, which records:

- users below 1,000 values
- the alternative user-across-windows median
- the fraction of distinct stamps
- the date/UTC+8 consistency

`verify.sh` re-derives each sample with a separate line splitter (no csv
module) and compares bytes, sha256, index fields, floors, the constant-sample
fraction and the manifest totals.

## Scripts

`download.sh` uses resumable curl into `.part` files, then validates size,
hash, license and schema. `build.sh` and `verify.sh` call
`scripts/kuairand_time_ms.py`. Everything is standard-library Python and
streams the CSVs. Logs go to `.data/logs/kuairand_1k_feed_impression_time_ms_i64/`.
