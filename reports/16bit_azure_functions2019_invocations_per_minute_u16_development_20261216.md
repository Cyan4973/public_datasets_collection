# Azure Functions Trace 2019 per-minute invocation counts uint16 development

## Outcome

Accepted `azure_functions2019_invocations_per_minute_u16` after one repair cycle. Cycle 1 asked for exact-duplicate removal: 25.8% of samples had been byte-identical copies of other samples, mostly cron-timer vectors.

This is the first family in the corpus to hold per-minute serverless invocation rates. The other Azure Public Dataset recipes collect different files and quantities: blob2020 BlobBytes u32, AKS pod lifetimes u32, Copilot prompt tokens u32 and VM CPU utilization f64. The only other serverless family is the Huawei 2025 per-request latency family (f64).

## Source and rights

- Source: Microsoft AzurePublicDataset, release `dataset-functions-2019`, `azurefunctions_dataset2019_azurefunctions-dataset2019.tar.xz`
- Bytes: 142,968,140
- SHA-256: `aff8b3ca7240a41a109e4ee598e0a96e45fcb92e7b8395ac19cb3748cd260d89`
- License: CC BY 4.0

The License section of `AzureFunctionsDataset2019.md` states that the data is licensed under a CC-BY Attribution License and links the repository `LICENSE`, which is the CC BY 4.0 legal code. The same page lists the exact pinned release URL. `download.sh` re-fetches both files and checks their content on every run. Cite Shahrad et al., "Serverless in the Wild", USENIX ATC 2020.

## Shape and conversion

Each natural record is one row of `invocations_per_function_md.anon.dNN.csv`: one (HashOwner, HashApp, HashFunction, Trigger) on one 24-h day, followed by 1,440 per-minute invocation counts. Each kept row becomes one sample of 1,440 little-endian uint16 values (2,880 bytes) in minute order. Values are not scaled or clamped.

The recipe takes days d01..d03, a contiguous block of the 14 published days. Rows are skipped whole and listed, in this order:

1. any minute count above 65,535;
2. the modal minute value covers at least 99% of the day (mostly all-zero rows of rarely invoked functions);
3. the 2,880-byte vector is byte-identical to one already kept in the block, in (day, row) order; only the first occurrence is kept.

Trigger and hash prefixes appear in the index as metadata only.

## Accepted output

- Rows parsed: 140,382 (d01 46,412; d02 46,889; d03 47,081)
- Skipped over u16: 14 (max 151,835)
- Skipped near-constant: 69,135 (64,922 with modal value 0)
- Skipped exact duplicates: 18,410 (7,550 duplicate a first occurrence from the same day)
- Primary samples: 52,823 (17,615 / 17,610 / 17,598 per day), all distinct
- Primary values: 76,065,120
- Primary bytes: 152,130,240
- Sample size: 1,440 values for every sample
- Kept max: 58,257
- Values above 255: 946,672 (in 3,322 samples); above 4,095: 87,089 (in 332 samples)
- Zero fraction over kept values: 0.733 (0.849 over all parsed rows); next most common values 1 (10.7%), 2 (3.3%), 3 (1.4%)
- Kept rows by trigger: http 19,519, timer 14,739, queue 10,443, orchestration 3,228, event 2,743, storage 1,474, others 677
- Aggregate decoded SHA-256 (index order): `cfca494c80319e91b51dded65d7c4dda911e4b593124779ed3db17320f8926a5`
- Strict v2: OK. Nearest family is `tr_ood:acs_pums_person_eng` (fdist 0.2508, d_bf 0.404, c_top3 0.496). best_bf 21.02 with `zl.range_pack`; gap_pct -5.97.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by me, exit 0, 32 s. The verifier is independent of the builder: it uses a raw LZMA decoder and its own tar walker. It re-derives every sample byte, index field, skip list, duplicate statistic and manifest total, and rejects shared sha256 values.
- Third-path spot check: 5 d02 samples (event row with max 46,140; storage; two orchestration; http) match CSV rows extracted with system `tar -xJOf` exactly.
- Bytes, all 52,823 samples read with `struct`:
  - median sample: 88% zeros, 166 non-zero minutes, max 4;
  - per-sample zero fraction tops out at 0.9896, consistent with the <99% modal cap;
  - 51,826 distinct cyclic-rotation classes, so phase-shifted copies are negligible;
  - 1,333 of 16,748 same-function pairs on consecutive kept days agree in at least 99% of minutes.
- Fill warning: this is the highest per-file mode share among the 6 sampled single-day files (0.9826). It is not a family-wide fill (zeros are 73.3% of all values). Zeros are real "no invocations" minutes, which is how this workload behaves.
- Width: 6.3% of samples need more than 8 bits, so uint16 is the smallest standard width for the population and nothing is widened.
- Rights: I read the downloaded LICENSE and the dataset page. CC BY 4.0 covers this exact release asset. The scripts contain no credentials. IDs are salted HMAC hashes, so there is no personal data.
- Novelty: `novelty.py` shows no reuse of this tarball. The type and instrument queries return nothing; the archive query returns only other Azure quantities at 32 and 64 bits. Nothing matches downstream.

Known, accepted limitations:
- Because duplicates are removed, timers are under-represented relative to the source population.
- Near-duplicates (a timer with one missed tick, the same function on consecutive days) are kept as natural day-to-day records.
