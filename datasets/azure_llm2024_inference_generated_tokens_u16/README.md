# Azure LLM Inference Trace 2024: per-request token counts (uint16)

Per-request token counts from two production Azure LLM inference services,
taken from the Microsoft Azure Public Dataset "Azure LLM inference trace 2024".
That trace is the data of DynamoLLM (HPCA 2025), collected 10-19 May 2024.
Each request row has three fields: `TIMESTAMP`, `ContextTokens` and
`GeneratedTokens`.

- Primary material: `GeneratedTokens`, the number of output tokens per
  request.
- Second primary quantity: `ContextTokens`, the number of input/context tokens
  of the same request.

## Source and license

- Page: <https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md>
- Release `dataset-llm-2024` has two assets, pinned by size and sha256 (the
  GitHub release digests):
  - `AzureLLMInferenceTrace_code_1week.csv`: 691,989,454 bytes, code-completion
    service, 2024-05-10 to 2024-05-16 UTC
  - `AzureLLMInferenceTrace_conv_1week.csv`: 1,135,195,393 bytes, conversation
    service, 2024-05-12 to 2024-05-18 UTC
- License: CC BY 4.0. The page says: "The data is made available and licensed
  under a CC-BY Attribution License (…/LICENSE). By downloading it or using
  them, you agree to the terms of this license." `download.sh` re-checks the
  LICENSE text and the page sentence on every run.
- Citation: Stojkovic, Zhang, Goiri, Torrellas, Choukse, "DynamoLLM: Designing
  LLM Inference Clusters for Performance and Energy Efficiency", HPCA 2025.

## Output

There are four primary series. Quantities and services are never
interleaved, and each series has one sample per UTC day.

| series | source column | service | samples |
|--|--|--|--|
| `generated_tokens_code_u16` | GeneratedTokens | code | 7 (2024-05-10..16) |
| `generated_tokens_conv_u16` | GeneratedTokens | conv | 7 (2024-05-12..18) |
| `context_tokens_code_u16` | ContextTokens | code | 7 |
| `context_tokens_conv_u16` | ContextTokens | conv | 7 |

Sample path: `samples/<id>/<series>/<YYYYMMDD>.u16`. Each sample is a raw
little-endian uint16 file holding every request of that service on that UTC
day, in file order. In the probes, file order is invocation-timestamp order.
The build counts any timestamp decreases in
`filtered/<id>/ingest_stats.json`.

Realized size (build of 2026-12-19): 16,803,695 code requests and 27,303,999
conv requests, 88,215,388 values in all. Each quantity takes 88,215,388 bytes,
so the dataset totals 176,430,776 bytes in 28 samples. Code requests per day
range from 929,659 to 3,210,786; the low days are Saturday 05-11 and Sunday
05-12, the real weekly cycle of the service. Conv requests per day range from
2,480,669 to 4,778,612. No timestamp ever decreases (rows are in timestamp
order) and no token count is zero.

### Sample boundary

Each release file is one continuous week of request log for one service. The
UTC calendar day is the natural boundary of that log, and each day file holds
one full day: the probes found the first and last rows within a second of
midnight. Samples are not split further (no hourly or fixed-size sharding).
The alternative would be two whole-week samples of 17M and 27M values. Because
the two services start on different days, both series of one service have 7
samples, but the code and conv samples cover different dates.

### Why separate series per service

Both services report the same quantity in the same unit, but their
distributions differ. GeneratedTokens has a median of about 8-9 for code and
about 39-41 for conv. Conv mostly stops at 1200 tokens, and a few requests reach 1500 on
05-14 and 05-18. Keeping each service in its
own series keeps every series a single regime.

Strict v2 on the full build (`tools/autocollect/strict_v2.py gate`, 2026-12-19)
returned verdict OK. No series is redundant against the corpus, there are no
sibling clones, and the gate raised no fill or interleave warnings.

| series | nearest family (fdist) | best_bf | closest bf/top-3 neighbour |
|--|--|--|--|
| gen/code | FAIR-MAST RGB camera (0.21) | 3.00 | MESSENGER FIPS TOF: fdist 0.22, d_bf 0.055, c_top3 0.055 |
| gen/conv | census PUMS person weight (0.28) | 2.09 | the same family: d_bf 0.001, c_top3 0.21 |
| ctx/code | LCLS MEC VISAR streak (0.31) | 1.30 | the same family: d_bf 0.15 |
| ctx/conv | LCLS MEC VISAR streak (0.26) | 1.37 | the same family: d_bf 0.10 |

ContextTokens compresses poorly (best_bf about 1.30-1.37, zlib about
1.15-1.18x; the modal value covers about 1% of each sample). It is kept as its
own series because the full-build gate found it neither redundant nor a
sibling clone.

## Validation and missing values

- `download.sh` checks each asset's size and sha256, the exact header, and
  that the first MiB parses as well-formed rows. It uses
  `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into `.part`
  files, with no `--max-time`.
- `build.sh` parses with the `csv` module. Timestamps go through
  `datetime.fromisoformat`, so no fixed format is assumed: rows without
  microseconds or with a `T` separator also parse. Each timestamp must carry a
  UTC offset and is converted to UTC to assign the day.
- The following are fatal: a wrong header or field count, an empty, signed,
  fractional or non-integer count, a count above 65535, a row outside the
  service's 7-day window, or a missing day. No row is dropped silently.
- Zero values are kept. They are counted per sample (`zero_count` in the
  index) and per series (`ingest_stats.json`).
- A sample with fewer than 1,000 values, fewer than 16 distinct values, or a
  modal share of 99% or more fails the build.
- `verify.sh` re-derives every sample with an independent parser: raw binary
  line splitting, string-level UTC day assignment, and `struct` packing. It
  checks byte equality, the index statistics, the counters, that there are no
  stray files, the floors, and the manifest totals.

## Scripts

- `download.sh`: LICENSE, dataset page, and the two CSVs (about 1.83 GB).
- `build.sh`: `scripts/build_service_days.py`
- `verify.sh`: `scripts/verify_service_days.py`
