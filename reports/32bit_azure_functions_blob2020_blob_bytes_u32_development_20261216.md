# Azure Functions Blob Access Trace 2020 BlobBytes uint32 development

## Outcome

Accepted `azure_functions_blob2020_blob_bytes_u32`, built from the official Microsoft Azure
Public Dataset release of the Azure Functions Blob Access Trace 2020 (the trace behind the
SoCC 2021 paper *Faa$T*). It took two repair cycles:

1. Restore chronological order inside each sample, and skip region-days where one value
   covers >= 99% of accesses.
2. Skip region-days with fewer than 16 distinct values. These are the q2d 10 B/28 B
   control-blob polling stream after 2020-12-03, which escaped the 99% rule, and
   single-app nxi days.

The family is a new quantity for the corpus: the size of the storage object touched by each
access in a serverless workload trace. The nearest local storage families measure other
quantities. Block-I/O offsets (`alibaba_ebs2020_block_io_offsets_u64`) and request latency
(`huawei_cloud2025_serverless_request_latency_f64`) are different quantities. Catalog file-size
fields in registry metadata recipes come from a different generation process.

## Source and rights

- Source: `https://github.com/Azure/AzurePublicDataset/releases/download/dataset-functions-blob-2020/azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2`
- Compressed bytes: 900,450,549 (single bzip2 stream, CRLF CSV, 11 columns)
- SHA-256: `5f8fc581d14d55f114b3f7bdc159bc7a22294e8053ad9d871f188cf4f146454b`
- Description page: `AzureFunctionsBlobDataset2020.md`, revision 1, 20210904
- License: CC BY 4.0

The dataset page says "The data is made available and licensed under a CC-BY Attribution
License", links the repository LICENSE (the CC BY 4.0 legal code), and gives the exact
pinned asset URL under "Downloading". `download.sh` re-checks both on every run. All
identifier columns are HMAC-SHA512 salted hashes and are never emitted.

## Shape and conversion

- **Natural record:** one sample is the full access log of one `AnonRegion` on one UTC
  day (`Timestamp // 86,400,000`).
- **Order:** values are stable-sorted by the source `Timestamp`, with ties kept in file
  order. The published file is an export shuffle: every 2M-row block spans all 14 days,
  with 50% backward time steps.
- **Values:** `BlobBytes` is printed as `N.0`. Each value is required to be a non-negative
  integer and is stored unchanged as raw little-endian uint32.
- **Not emitted:** IDs, ETag, BlobType and the Read/Write flags.
- **Skip rules:** listed in `ingest_stats.json` and re-derived independently by verify.
  - 122 groups below 1,000 accesses (11,248 rows)
  - 17 groups whose modal value is >= 99% (4,451,566 rows): q2d 11-26..12-02, all 28 B;
    kjy, 10,200/10,327 B
  - 9 groups with fewer than 16 distinct values (5,018,780 rows): q2d 12-03..12-06, 4
    distinct, the 10/28 alternation; nxi 11-23..11-26 and 12-02, 2-7 distinct
- **Distinct-value gap:** the skipped groups have 2-7 distinct values; the smallest emitted
  sample has 31.
- **Missing values:** only 3 rows (blank BlobBytes) are dropped. No value is >= 2^32.

## Accepted output

- Source rows: 44,282,912. Kept: 44,282,909. Dropped: 3.
- Primary samples: 179, covering 17 of 28 regions; 10 regions on all 14 days.
- Primary values: 34,801,315
- Primary bytes: 139,205,260
- Sample size: minimum 1,154 values, median 26,240 values, maximum 2,404,643 values.
- Value range: 0 to 1,910,124,864.
  - 52.95% > 255
  - 4.37% > 65535; every sample has some
  - 0.067% > 2^24-1
  - 0.080% zero
  - 515,793 distinct values
- Per-sample modal share: median 0.191, maximum 0.9896 (kjy 2020-11-24). 10 samples are
  above 0.8, holding 14.7% of values.
- 34.46% of values are 10 B or 28 B, and 99.99% of those come from the nd6 region-days
  2020-11-26..12-06. These are control-blob polling mixed with real heavy tails: 785-46,258
  distinct values per day, and ~20k-56k values > 65535 per day.
- Strict v2: OK. Nearest family is `tr_train:power_global_active` at fdist 0.3036; best_bf
  4.144 (`zl.field_lz`); production gap -8.07%.

## Judge checks

- **Gate:** `gate.py staging/azure_functions_blob2020_blob_bytes_u32` PASS, no warnings.
- **Verify:** the judge ran `verify.sh` (exit 0, about 6 minutes). Its separate
  BZ2Decompressor/byte-split parser re-derived all 179 samples byte-for-byte. Drop counters,
  the three skip lists and row totals, index fields and manifest totals all agree. Row
  accounting closes exactly.
- **No network or credentials:** `build.sh`, `verify.sh` and `scripts/*.py` contain none.
- **Bytes:** the judge decoded every sample with stdlib `array('I')`, and spot samples with
  `struct '<I'`:
  - dk4, ayi, bey, sxy, nd6, jme, kjy and x5y.
  - Global percentages, distinct count and the 10/28 share exactly match the README and
    manifest.
  - No duplicate sample hashes.
  - Every sample uses values above 16 bits.
- **Fill warning:** the Strict v2 `mode_share` is the maximum over 6 spaced files. Its
  0.9445 is exactly kjy_20201202 (10,980 of 11,625 at 10,200 B). That is a real fixed-size
  blob read by one app in a region that holds 0.13% of the output, not a placeholder fill
  value.
- **Rights:** the judge read the downloaded description page (sha256 `496668...`) and the
  LICENSE (sha256 `9bbc1ea9...`, CC BY 4.0 legal code).
- **Novelty:** `novelty.py --url/--terms/--type/--instrument/--archive/--vocabulary` found no
  other use of this file and no object-size access-trace family.
- **Known nit, not blocking:** the README "Probe facts" section still has a stale
  parenthetical, "the emitted full build: 3.82% and 0.070%", from repair cycle 1. The
  authoritative manifest and the README "Realized output" section carry the correct 4.37%
  and 0.080%.
