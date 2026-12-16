# Azure Functions Blob Access Trace 2020: per-access blob object size (BlobBytes), uint32

Status: staging draft, built and verified 2026-12-15 (repair 1: chronological
order inside each sample, degenerate region-days skipped; repair 2:
low-alphabet region-days with fewer than 16 distinct values skipped).

## Realized output (full build)

- Rows read: 44,282,912. Kept: 44,282,909. Dropped: 3, all with a blank
  BlobBytes. No value is >= 2^32; the maximum kept value is 1,910,124,864.
- 179 samples, 34,801,315 values, 139,205,260 bytes. The median sample has
  26,240 values; sizes range from 1,154 to 2,404,643 values.
- The source has 28 regions. 17 of them are emitted (q2d and nxi drop out
  entirely). 122 small region-day groups (11,248 rows in all) are below the
  1,000-access floor, 17 degenerate region-days (4,451,566 rows) are skipped
  by the modal-share rule, and 9 low-alphabet region-days (5,018,780 rows)
  are skipped by the distinct-value rule (see below); all three lists are in
  ingest_stats.json. Emitted accesses are very skewed across regions
  (accesses, emitted days): nd6 13,223,689 (13), dk4 8,599,315 (14), ayi
  6,251,265 (14), bey 2,526,394 (14), 7cr 1,971,442 (6), 6ex 681,309 (14),
  49e 531,489 (14), 1et 366,004 (14), cre 185,525 (14), iic 131,439 (14),
  m7p 113,756 (14), 68h 79,762 (8), sxy 46,386 (5), kjy 43,697 (4), jme
  31,162 (14), x5y 11,125 (1), sgr 7,556 (2). 10 regions are emitted on all
  14 days (1et, 49e, 6ex, ayi, bey, cre, dk4, iic, jme, m7p).
- Value distribution over all emitted samples: 52.95% > 255, 4.37% > 65535,
  0.067% > 2^24-1, 0.080% zero, 515,793 distinct values. Most values would
  fit in 16 bits; the 32-bit width is needed for the heavy tail, not for most
  values. The head probe's ~17% above 65535 did not hold for the full file.
- Per-sample distinct values: minimum 31 (then 35, 39, 50, 70, ...); the
  skipped low-alphabet days had 2 to 7, so the cut at 16 sits in a clean gap.
- Modal share per emitted sample: median 0.191, maximum 0.9896 (kjy
  2020-11-24, value 10200, 10,721 accesses, just under the 0.99 cut); 10
  samples are above 0.8: nd6 2020-11-28..12-02 (value 28, 0.87 to 0.94), kjy
  11-23 (10100, 0.83), 11-24 and 12-02 (10200, 0.99 and 0.94), iic 11-27 and
  11-28 (value 36, 0.83 and 0.80).
- 34.46% of the remaining emitted values are 28 or 10. Of those 11,992,830
  values, 11,991,950 (99.99%) come from the nd6 region-days 2020-11-26..12-06;
  the other 880 are scattered over ayi, x5y, 49e and dk4. Source scan (full
  file, all regions): every 10 B and 28 B access in nd6 and q2d goes to the
  same 4 AnonBlobNames, two holding 28 B and two holding 10 B (one of each
  pair takes 85-97% of that size's accesses). The same four blob hashes appear
  in both regions, and they are shared by 9 apps in nd6 and 7 in q2d. Only
  28 B is read until 2020-12-02. 10 B reads start on 2020-12-03 (nd6 249,553
  vs 747,087 28 B). From 12-04 the two come in pairs: per-day 10/28 counts
  are equal to within 0.1%, e.g. 1,125,615 / 1,125,615 in nd6 on 2020-12-05. This is the control-blob polling
  stream; it is not spread over independent application payloads. In nd6 it
  is 57-94% of each day from 11-26 (about 91-94% on 12-04..12-06). Those
  nd6 days still have real heavy tails, with 785 to 46,258 distinct values per
  day, so they pass both skip rules and are kept. The polling stream was
  dropped only where it made up the whole region-day (q2d).

## Source

- Page: <https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsBlobDataset2020.md>
  (revision 1, 20210904), the trace behind the SoCC 2021 paper *Faa$T: A
  Transparent Auto-Scaling Cache for Serverless Applications*.
- File: release `dataset-functions-blob-2020`,
  `azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2`,
  900,450,549 bytes, sha256
  `5f8fc581d14d55f114b3f7bdc159bc7a22294e8053ad9d871f188cf4f146454b`. Both values
  come from the GitHub release page and a range GET (`content-range: bytes 0-0/900450549`).
- License: CC BY 4.0. The dataset page says: "The data is made available and
  licensed under a CC-BY Attribution License
  (https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE)."
  `download.sh` re-checks both the page sentence and the LICENSE legal code.
- Content: a per-application random sample of Azure Functions blob accesses
  from 2020-11-23 to 2020-12-06 (14 UTC days). Columns: `Timestamp` (ms),
  `AnonRegion`, anonymized user/app/invocation/blob IDs, `BlobType` (MIME
  type), `AnonBlobETag`, `BlobBytes`, `Read`, `Write`.

## What is collected

One primary series, `blob_bytes_u32`: the `BlobBytes` column ("Number of
bytes of the blob"), stored as raw little-endian uint32.

- Natural record: all accesses of one `AnonRegion` on one UTC day, from
  `Timestamp // 86400000`. Region-days with fewer than 1,000 accesses are not
  emitted; they are listed in `filtered/<id>/ingest_stats.json`.
- Order inside a sample: stable-sorted by `Timestamp` (millisecond
  resolution); rows with equal timestamps keep their source file order. Values
  themselves are never sorted, only the access order is restored. Why: the
  publisher's file is a full export shuffle. In the probed head, 53,598 of
  106,971 consecutive row pairs go back in time and no ascending run is longer
  than 10 rows; the acceptance judge found that every 2M-row block of the file
  spans all 14 days with exactly 50% backward time steps. The shuffle also
  hits regions unevenly: kept in file order, large regions came out near
  random (nd6 and q2d: 0.49 backward steps) while small ones were nearly
  chronological (sgr: 0.006). So file order was neither natural nor
  consistent across samples, and the earlier "keep file order" choice was
  replaced by time order.
- Degenerate region-days are skipped: a group that reaches the 1,000-access
  floor is still not emitted if its most common BlobBytes value accounts for
  >= 99% of its accesses (integer test `mode_count*100 >= 99*n`). On this
  build that removes 17 groups, 4,451,566 values:
  - q2d 2020-11-26, 11-27, 11-28, 11-29, 11-30, 12-01, 12-02: value 28
    (all but 2 accesses per day; 4,856 to 1,095,523 accesses per day)
  - kjy 2020-11-25, 11-26, 11-27, 11-28, 11-29, 11-30, 12-01, 12-03: value
    10200 (99.38% to 99.86%)
  - kjy 2020-12-05, 12-06: value 10327 (99.91% and 99.85%)

  Each index row records `mode_value`, `mode_count` and `mode_share`, and
  verify fails if any emitted sample reaches the 0.99 share.
- Low-alphabet region-days are skipped: a group that passes both rules above
  is still not emitted if it has fewer than 16 distinct BlobBytes values. Why:
  after 2020-12-03 the q2d control-blob polling stream that the modal-share
  rule removed alternates between two blobs (10 B and 28 B, about 50/50,
  about 1 bit of entropy), so no single value reaches 99% and the stream
  escaped that rule. On this build the rule removes 9 groups, 5,018,780
  values:
  - q2d 2020-12-03 (731,088 values, 4 distinct), 12-04 (1,013,457, 4), 12-05
    (1,568,443, 4), 12-06 (1,652,822, 4)
  - nxi 2020-11-23 (3,396, 2), 11-24 (3,401, 2), 11-25 (3,422, 2), 11-26
    (2,850, 4), 12-02 (39,901, 7): single-application near-constant blobs

  Each index row records `distinct_values`; verify recomputes the skipped list
  and fails if any emitted sample has fewer than 16 distinct values.
- Reads and writes stay in one series. Both report an object size, and the
  probed head is about 87% reads. Per-sample read and write counts are in the
  index. Emitting both copies of a row never happens: each row gives one value.
- Not emitted: the IDs, the ETag, BlobType, and the Read/Write flags. They are
  opaque hashes or flags (proxies).

## Probe facts (from small range requests; the full file was not read)

- The first 2 MiB decompress to 106,971 rows, about 50k rows per compressed
  MB, so the full file has about 46M rows and about 184 MB of uint32 output.
- BlobBytes: no blank, negative or non-integral values. Maximum 514,294,067
  (< 2^32) in the head. About 17% of head values exceed 65535 and 0.5% are 0
  (the emitted full build: 3.82% and 0.070%; see above). The most common
  values are small repeated sizes (30, 36, 164, 327 B).
- Regions: the head has 8 regions (6ex 84%, iic 15%). A bz2 block at 50% of
  the file has 22 regions, led by nd6 and q2d. A block at the end of the file
  is mostly ayi and bey. Region sizes are very skewed; the region-day
  grouping is kept anyway rather than merging regimes.
- No quoted fields were seen. BlobType values such as
  `BlockBlob/text/plain; charset=utf-8` contain no comma in the probes. The
  build still uses `csv.reader` and rejoins BlobType if an unquoted comma ever
  appears.

## Missing-value policy

A row is dropped, and counted per reason, if any of these hold:

- BlobBytes is blank, non-numeric, non-finite, negative, non-integral, or
  >= 2^32
- the timestamp, region, or Read/Write flag is malformed
- the field count cannot be repaired
- the timestamp falls outside 2020-11-23..2020-12-06 UTC

The build and verify fail if drops exceed 0.01% of rows, or if more than 10
values are >= 2^32. That many large values would mean the recipe should be
uint64. Zero values and exact duplicate rows are real source rows and are kept.

## Scripts

- `download.sh`: fetches LICENSE and the dataset page (content checks), then
  the trace with resumable curl, checks its size and sha256, and validates the
  bzip2 magic, the exact header, and the rows in the first MiB.
- `build.sh` -> `scripts/build_region_days.py`: reads the file with
  bz2.BZ2File and csv.reader, groups rows by region-day (keeping each row's
  ms-within-day), applies the floor, the modal-share rule and the
  distinct-value rule, stable-sorts
  each emitted group by timestamp, and writes samples,
  `index/<id>/samples.jsonl`, and `filtered/<id>/ingest_stats.json` (row
  accounting, drop reasons, per-region per-day counts, skipped small,
  degenerate and low-alphabet groups).
- `verify.sh` -> `scripts/verify_region_days.py`: an independent re-derivation
  using a raw BZ2Decompressor and byte splitting, its own time ordering
  (sorting `(ms, file index, value)` tuples) and its own mode and distinct
  tally. It checks
  that the file is a single complete bzip2 stream, that every sample matches
  the re-derived bytes, that the index fields and stats counters agree, that
  the skipped degenerate-group and low-alphabet-group lists and row totals
  match, and that no emitted sample has a modal share >= 0.99 or fewer than 16
  distinct values. It also checks
  for stray files, the floors, the presence of values above 65535, and the
  manifest totals.

Expect each pass to take several minutes of single-core CPU, since about
5.8 GB of text is decompressed.

## Citation

Romero et al., "Faa$T: A Transparent Auto-Scaling Cache for Serverless
Applications", ACM SoCC 2021. Data: Microsoft Azure, AzurePublicDataset.
