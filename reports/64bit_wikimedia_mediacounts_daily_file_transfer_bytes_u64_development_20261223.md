# Wikimedia mediacounts daily per-file transfer bytes uint64 development

## Outcome

Accepted `wikimedia_mediacounts_daily_file_transfer_bytes_u64` after one repair cycle.

The family holds the bytes the Wikimedia upload CDN serves per media file per day. Each value is one media file's total response body bytes for one UTC day, covering the original and all its thumbnails and transcodes. Values come from the Wikimedia Analytics mediacounts job and keep the file's base_name order.

It is a new source: no local, downstream or registry family uses mediacounts. The nearest 64-bit byte-counter families (`cesnet_ts24_institution_traffic_bytes_u64`, `tor_collector_relay_extrainfo_byte_history_u64`, `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`) are per-entity time series. This one is a cross-sectional, heavy-tailed distribution over files.

The repair dropped the 7 dates from 2025-04-01 to 2026-10-01. Upstream changed what field 2 counts between 2025-01-01 and 2025-04-01: per-response overhead (+~1.2 KB per transfer) is now included, and the zeros and sub-KB tail disappear. The repair also added a regime guard to verify.

## Source and rights

- Source: https://dumps.wikimedia.org/other/mediacounts/daily/, files `mediacounts.YYYY-MM-DD.v00.tsv.bz2` for the 1st of Jan/Apr/Jul/Oct, 2019-01-01..2025-01-01 (25 files, 528–936 MB of bz2 each).
- Pins: `scripts/resources.tsv` holds each file's total size, nginx ETag, Last-Modified and prefix SHA-256. Every chunk must come back as a 206 with `If-Match` honoured, the pinned Content-Range total and the pinned Last-Modified.
- Schema: `README.txt` (sha256 `58cea5fd…`, 11,086 B). It defines field 2 as "Total number of response bytes sent to the users for that file (and its transcodings)". Requests counted are HTTP 200, plus 206 with a Range starting `bytes=0-`.
- License: CC0-1.0.
  - mediacounts `readme.html`: "All Analytics datasets are available under the Creative Commons CC0 dedication."
  - `legal.html`: "All Analytics datasets are available under the Creative Commons Zero (CC0) public domain dedication, unless otherwise specified."
  - download.sh re-fetches both pages and fails if either sentence is missing.
- Safety: rows are aggregates per public media file name. No IPs, user agents or users appear, and base names are not emitted into the samples.

## Shape and conversion

Each sample is the fixed leading byte range 0..16,777,215 of one daily file. A whole file would be about 40M rows (about 320 MB of u64), and the 25 files together would exceed the 1 GB cap. The rule follows the bounded-leading-range precedent of the PubChem, ATLAS HepMC and Alibaba EBS recipes.

Decode steps:

- `bz2.BZ2Decompressor().decompress` runs once and returns the complete bz2 blocks; reaching end of stream is an error.
- The trailing partial line is dropped.
- Every line must have exactly 25 tab-separated fields, a `/`-rooted base_name, and a field 2 matching `[0-9]+`.
- `int(field2)` is packed `<Q` unscaled, in file order, with zero rows kept.

The leading range always runs `/favicon.ico`, then `/math/` formula PNGs (4.1–13.4% of rows), then small-wiki directories, then `/wikipedia/commons/0/0x/` (67–78% of rows). Commons and math paths are MD5-hash-sharded, so the slice behaves like a hash-uniform subset rather than a semantic one.

Exclusions:

- 2015–2018: in those years the leading range is dominated or entirely filled by math PNGs, a different value regime.
- 2025-04-01 onward: the upstream field-2 definition change.

Fields 1 and 3–25 are not emitted.

## Accepted output

- Primary series: `mediacounts_file_transfer_bytes_u64` (uint64, little-endian, native_numeric)
- Samples: 25
- Values: 16,735,064, from 653,865 to 688,853 per sample (median 668,400)
- Primary bytes: 133,880,512
- Downloaded: 25 × 16,777,216 = 419,430,400 bytes, plus 3 documents (19 KB)
- Zeros: 27,392 in total, present in every sample (68–2,484 per sample)
- Values < 1024: 3.13–5.84% per sample
- Values ≥ 2^32: 789 (4.71e-05), with 21–57 in every sample
- Global maximum: 11,713,792,901,262 (44 bits, 2025-01-01, `Nosferatu_(1922…).webm`)
- Per-sample distinct share: 49–59%
- Strict v2 (driver): verdict OK, best ratio 2.960 (`zl.sparse_num`), production gap −7.59%.
  - Nearest: `sec_form13f_infotable_holding_value_usd_i64`, fdist 0.178 (threshold 0.15), d_bf 4.9%, c_top3 5.0%, gap −4.85%.
  - Then `covid19_demographics_population_i64` (fdist 0.28) and `tor_collector_relay_extrainfo_byte_history_u64` (fdist 0.55).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

Width note: uint64 is the native type of a summed byte counter and the narrowest lossless width, since every sample has values above 2^32. The bulk is low, though:

| byte plane (LE) | 0 | 1 | 2 | 3 | 4 | 5–7 |
|---|---|---|---|---|---|---|
| non-zero share | 99.3% | 99.4% | 50.6% | 3.6% | 0.0047% | 0 |

This is a thinner high tail than the accepted SEC 13F family (4.4e-04 of values at or above 2^32).

## Judge checks

- `python3 tools/autocollect/gate.py staging/wikimedia_mediacounts_daily_file_transfer_bytes_u64`: PASS with no warnings.
- `bash staging/.../verify.sh`: passed in 2 min 18 s, and the verify_summary matches the manifest (25 / 16,735,064 / 133,880,512).
- Independent decode: I ran `bzip2 -dc` on the 2022-07-01 prefix and parsed field 2. The stored uint64 values match exactly over all 673,272 common rows.
- Regime check: I recomputed bytes per transfer for unchanged `/math/` PNGs.

  | boundary | median delta | p10–p90 |
  |---|---|---|
  | 2024-07 → 2024-10 | 0 | 0 |
  | 2024-10 → 2025-01 | 0 | 0 |
  | 2025-01 → 2025-04 (excluded side) | +1,208 | +1,196..+1,251 |

  This confirms the cut at 2025-01-01.
- Near-duplicates: across four sample pairs, under 0.01% of 4-value windows are shared, and joint zlib gains 0%.
- Distributions: I computed the bit-length histogram and byte-plane usage over all 25 samples with `struct`. I traced the largest value and the zero rows back to real source rows.
- Rights: I read the downloaded `readme.html` and `legal.html` myself. Neither build.sh, verify.sh, mediacounts.py nor download.sh contains credentials.
- Novelty:
  - `novelty.py --url/--terms`, through a /tmp wrapper because `--url` crashes on a malformed URL in another recipe, matches only `wikimedia_clickstream_enwiki` (same host, different dataset) and an unrelated Commons audio recipe.
  - `--type/--instrument/--archive` returns 0 families.
  - `--vocabulary` shows traffic_counts 64-bit members, all time series; Strict v2 does not find them close.
- Housekeeping: the seven excluded prefixes (2025-04-01..2026-10-01, about 117 MB) remain in `.data/downloads/<id>/`. Nothing declares or reads them, so they can be deleted.
