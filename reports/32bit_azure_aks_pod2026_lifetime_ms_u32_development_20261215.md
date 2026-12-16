# Azure Pod Trace 2026 pod-lifetime uint32 development

## Outcome

Accepted `azure_aks_pod2026_lifetime_ms_u32` from the pinned GitHub release `dataset-pods-2026` of the Microsoft Azure Public Dataset.

This is the first pod, container or job lifetime family in the corpus. The other Azure families come from different releases and measure different quantities:
- `azure_vm2019_cpu_utilization_readings_f64` (VM CPU utilization)
- the staging Functions blob-size and Copilot token recipes

The nearest operational-duration families are a different process: Huawei serverless request latencies f64, SGEMM kernel runtimes f32, and downstream statsbomb event durations.

## Source and rights

- Source: `https://github.com/Azure/AzurePublicDataset/releases/download/dataset-pods-2026/AzurePodDataset2026.tar.gz`
- Compressed bytes: 1,756,175,802
- SHA-256: `950386a6017c8ae855fa6010e13d6fc7e5edf2fde9555e1724f7aeddb4acfe8d` (equal to the publisher's `analysis/AzurePods2026/SHA256SUMS`)
- License: CC BY 4.0

What the evidence says:
- `AzurePodDataset2026.md`: "The data is licensed under the repository's Creative Commons Attribution 4.0 license. Code examples follow the repository's MIT license."
- `analysis/AzurePods2026/README.md`: "The data follows the repository's CC-BY 4.0 license".
- The repository `LICENSE` is the CC BY 4.0 legal code.

Identifiers are pseudonymized upstream and none are emitted. Timestamps are relative to a private origin.

Citation: Yu, Saurez, Goiri, Wang, Fonseca. *Unipool: Efficient Management of Pre-Provisioned Resources for Container Platforms.* SIGOPS ATC 2026, DOI 10.1145/3828523.3857110.

## Shape and conversion

- The archive is a gzip ustar file: README.md, manifest.json, then `part_0000.csv` .. `part_0671.csv`.
- Each shard is one 900,000 ms creation window, and each shard becomes one sample.
- Each value is `int(deleted_time) - int(created_time)`, the exact difference of the two native int64 ms columns. The publisher's reading example computes the same thing: `completed_duration_ms = deleted_ms - created_ms`.
- Values are written in `invocation_id` order: creation order, with the publisher's keyed tie-break.
- Rows with a blank `deleted_time` are dropped and counted per shard. The publisher calls a blank a missing lookup, not necessarily censoring.
- Resource columns (power-of-two floored floats), IDs, container counts and booleans are not emitted.
- `created_time` is always whole seconds. `deleted_time` is ms-granular on about 3.3% of rows, so ms is kept as the native unit.
- The 2 s floor is the publisher's deletion-matching floor (archive README: "deletion matching includes completed lifetimes of at least two seconds").
- The ~5-day maximum is reached in every window, including the last, so there is no truncation drift across the week.

## Accepted output

- Source rows: 85,570,448
- Blank `deleted_time` rows dropped: 19,768,534
- Negative or ≥ 2^32 differences: 0
- Primary samples: 672
- Primary values: 65,801,914
- Primary bytes: 263,207,656
- Minimum sample: 64,442 values
- Median sample: 97,466.5 values
- Maximum sample: 183,408 values
- Value range: 2,000 to 431,910,000 ms
- Whole-second values: 63,602,184 (96.7%)
- Strict v2: OK (best_bf 2.586, top op `zl.tokenize_numeric_sorted`, gap 0.09%, nearest fdist 0.211 to `nd:cms…Electron_vidNestedWPBitmap`). No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py staging/azure_aks_pod2026_lifetime_ms_u32`: PASS, no warnings.
- `verify.sh` run by the judge: exit 0, `verify=ok`. The independent decoder (zlib, ustar parser, byte split, struct) matched all 672 samples byte-exact. Row accounting closes, and the manifest totals match.
- build.sh and the scripts make no network calls and contain no credentials.
- Bytes: I unpacked 9 samples with `struct`, including shard 591, which has the most missing deletions (75%). All sha256 values match the index.
  - Every shard has min 2,000 ms and max about 4.3e8 ms.
  - Median 420–833 s; 66–79% of values exceed u16 and 4–20% exceed 2^24.
  - Top-value share is at most 3.5%; the main modes are 6–8 s, 15–16 s and about 606 s.
- Raw CSV of part_0000: `created_time` is 100% whole seconds. `deleted_time` is ms-granular on 2,968 of 138,615 rows, spread over all magnitudes above 10 s.
- Rights: I read the dataset page, the analysis README and LICENSE myself. The archive README and analysis README confirm the 2 s floor and the `completed_duration_ms` definition. The dataset page itself has neither.
- Novelty: `novelty.py --url/--terms`, `--vocabulary` and `--type/--instrument/--archive` found no existing lifetime family. Label: `new_quantity`.
- Noted, not a defect: shards 590–594 have elevated missing-deletion rates (35–75%), which looks like an upstream lookup gap. Their emitted values are the same quantity with the same distribution.
