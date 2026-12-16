# azure_functions2019_invocations_per_minute_u16

Per-function, per-minute invocation counts from the Microsoft Azure Functions
Trace 2019 (CC BY 4.0), stored as native little-endian `uint16`.

## Source

- Page: <https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsDataset2019.md>
  (revision 2, 20200618)
- Archive: release `dataset-functions-2019`,
  `azurefunctions_dataset2019_azurefunctions-dataset2019.tar.xz`,
  142,968,140 bytes, sha256 `aff8b3ca7240a41a109e4ee598e0a96e45fcb92e7b8395ac19cb3748cd260d89`
  (GitHub release asset digest). The old Azure blob URL answers 409 and is not used.
- License: CC BY 4.0 (dataset page "License" section plus the repository `LICENSE`).
  Cite Shahrad et al., "Serverless in the Wild", USENIX ATC 2020.

## What is collected

`invocations_per_function_md.anon.dNN.csv` has one row per
(HashOwner, HashApp, HashFunction, Trigger) per 24-h day, followed by 1,440
columns: the number of invocations in each minute. Each row is one natural
record and one sample: 1,440 `uint16` values (2,880 bytes), in file order.

- Days: d01..d03, a contiguous block of the 14 days. All 14 days would be about
  330k files and about 950 MB; downstream only needs about 100 MB per family.
- Skipped whole and listed, never clamped, in this order:
  - function-days with any minute count above 65,535;
  - function-days whose most common minute value covers at least 99% of the
    day, mostly all-zero rows of rarely invoked functions;
  - function-days whose 2,880-byte `uint16` vector is byte-identical to one
    already kept earlier in the d01..d03 block, in (day, source row) order.
    Only the first occurrence is kept. The skipped rows go to
    `filtered/<id>/skipped_duplicate_rows.tsv` with the name of the kept first
    occurrence.
- Trigger group and hash prefixes are kept in the index as metadata only.

## Realized output (d01..d03)

- 140,382 function-day rows parsed. Skips: 14 for a count above 65,535
  (4 / 5 / 5 per day, max 151,835); 69,135 as near-constant (64,922 of them
  with modal value 0); 18,410 as exact duplicates (5,799 / 6,236 / 6,375 per
  day; 7,550 of them duplicate a first occurrence from the same day).
- 52,823 rows kept (152,130,240 bytes), all distinct 1,440-vectors. Kept max is
  58,257.
- Zero fraction is 0.849 over all parsed rows and 0.733 over kept values. Next
  most common values: 1 (10.7%), 2 (3.3%), 3 (1.4%). 946,672 kept values are
  above 255 and 87,089 are above 4,095.
- Kept rows by trigger: http 19,519, timer 14,739, queue 10,443,
  orchestration 3,228, event 2,743, storage 1,474, others 677.

## Things to know

- Fill: zeros are 73.3% of kept values, under the 80% fill-warning threshold
  but heavy. There are no activity filters besides the 99% modal rule.
- Duplicates: the removed rows are mostly cron-style timers that fire once
  every N minutes from minute 0 in many different apps. Before dedup, the most
  repeated vector (one invocation every 5 minutes) had 4,010 copies, hourly had
  2,656 and every 3 minutes had 1,808. The top 10 are listed in
  `ingest_stats.json` (`most_repeated_vectors`). Each such vector now appears
  once, so the kept set has fewer rigid timers than the source does.
- Python 3.14 `tarfile` streaming members cannot be wrapped in
  `io.TextIOWrapper` (`_Stream` has no `seekable`), so the builder reads each
  selected member as bytes.

## Scripts

- `download.sh`: LICENSE and dataset page (content-checked), then the archive
  with resumable curl, size and sha256 checks, and an xz/tar head check.
- `build.sh` → `scripts/build_invocations.py`: tarfile `r|xz` stream, strict
  row validation, skip rules, exact-duplicate removal, samples, index,
  `ingest_stats.json`, `skipped_modal_rows.tsv`, `skipped_duplicate_rows.tsv`.
- `verify.sh` → `scripts/verify_invocations.py`: an independent raw-LZMA and
  hand-written tar walker that re-derives every sample byte, index field,
  skip list and statistic (including its own dedup), rejects shared sha256 or
  byte-identical sample files, and checks the manifest totals.
