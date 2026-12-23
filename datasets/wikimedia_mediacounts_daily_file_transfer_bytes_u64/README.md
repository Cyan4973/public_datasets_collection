# Wikimedia Mediacounts: daily per-file transfer bytes (uint64)

Status: staging draft. Downloaded, built, verified and gated on 2026-12-22. Repair
cycle 1 (2026-12-22) narrowed the date set from 32 to 25 dates (see "Excluded:
upstream field-2 definition change from 2025-04-01").

## What is collected

The Wikimedia Analytics **mediacounts** job aggregates the upload-cache-cluster
(upload.wikimedia.org) webrequest logs into one TSV per UTC day. Each row is
one media file (`base_name`). **Field 2** is the *total number of response
bytes sent to users for that file and all its thumbnails and transcodings*.
In the collected window (2019-01-01..2025-01-01) this is the sum of response
**body** bytes (evidence below).
It counts HTTP 200 responses and 206 responses whose Range starts at
`bytes=0-` (README.txt §2.1–2.2).

One sample is one daily file, `mediacounts.YYYY-MM-DD.v00.tsv.bz2`, dated the
1st of Jan/Apr/Jul/Oct, 2019-01-01..2025-01-01: **25 samples**. The daily files are 0.53–0.94 GB
of bz2, so each sample is the **fixed leading byte range 0..16777215 (16 MiB)**
of the file. This is the "bounded leading range of one natural file"
precedent (Alibaba EBS, PubChem, ATLAS HepMC recipes); there is no tiling and
no sharding. Every row decoded from that range is emitted, in file order, as an
unscaled little-endian `uint64`.

- Series: `mediacounts_file_transfer_bytes_u64` (one primary series, uint64 LE)
- Realized size: 653,865–688,853 rows per sample (median 668,400); **16,735,064
  values, 133,880,512 bytes** in total (`manifest.toml` `total_size_bytes`).
- Download: 25 × 16 MiB = 419,430,400 bytes, plus three small documents (19 KB).

## License

CC0-1.0. https://dumps.wikimedia.org/other/mediacounts/readme.html says "All
Analytics datasets are available under the Creative Commons CC0 dedication."
https://dumps.wikimedia.org/legal.html says "All Analytics datasets are
available under the Creative Commons Zero (CC0) public domain dedication,
unless otherwise specified." `download.sh` re-fetches both pages and fails if
either sentence is missing.

## Decode rule (fixed, identical for every file)

1. `curl -r 0-16777215` with `If-Match: <pinned ETag>`. The response must be
   206, with `Content-Range: bytes <have>-16777215/<pinned total>` and the
   pinned `Last-Modified`. `--max-filesize` blocks a full-file fallback. A
   partial prefix resumes by appending ranged chunks. 429 responses are
   retried with back-off; during probing the egress proxy returned 429 after a
   burst of HEAD requests.
2. `bz2.BZ2Decompressor().decompress(prefix)` is called **once**. It returns
   the text of every complete bz2 block. The truncated last block gives
   nothing, and the missing end of stream is expected: reaching `eof` is an
   error.
3. Drop the text after the last `\n` (the partial line).
4. Every remaining line must have exactly **25** tab-separated fields, a
   `/`-rooted base_name (newer files double-quote names that contain `"`), and
   a field 2 that matches `[0-9]+` and fits in uint64. Otherwise the build
   fails loudly.
5. `int(field2)` with no scaling, `struct.pack('<Q')`, file order, zero rows
   kept.

`verify.sh` re-derives every sample independently. It streams the prefix in
1 MiB feeds through the decoder, parses rows with a regex, and checks that the
system `bzip2 -dc` output matches byte for byte as a prefix. It compares the
stored bytes, recomputes min/max/zero/`>=2^32`/distinct counts from the stored
uint64 values, rejects degenerate samples (fewer than 400k rows, constant
values, distinct values under 10%, zeros over 5%), enforces the body-byte
**regime guard** (at least 1% of a sample's values must be < 1024; the kept
samples have 3.1–5.8%, post-change samples have 0–6 rows), and checks the
manifest `sample_count` and `total_size_bytes`.

## Why not 2015–2018 (homogeneity)

The base_name sort puts `/favicon.ico` first, then the `/math/<hash>.png`
formula renderings, then `/wikibooks|wikipedia|.../<lang>/`, and then
`/wikipedia/commons/`. Before about 2018 the math PNG region was huge, so a
16 MiB leading range covered almost nothing else. Estimated math rows by date,
from 1 MiB probes (hash-prefix coverage extrapolation) and a 16 MiB probe of
2015-01-01:

| date | est. /math/ rows | share of a 16 MiB range |
|---|---|---|
| 2015-01-01 | >775k (the whole 16 MiB range is math) | 100% |
| 2016-01-01 | ~1.48M | 100% |
| 2016-07-01 | ~472k | ~70% |
| 2017-01-01 | ~244k | ~35% |
| 2017-07-01 | ~156k | ~23% |
| 2018-01-01 | ~105k | ~15% |
| 2018-07-01 | ~83k | ~12% |
| 2019-01-01 .. 2020-01-01 | 60–87k | 9–13% |
| 2020-04-01 / 2026-10-01 (16 MiB, exact; 2026-10-01 is now excluded, see below) | 85,942 / 83,648 | 12.6% / 12.7% |
| 2019-01-01 .. 2025-01-01 (realized, 25 samples) | 26.9k–92.2k | 4.1–13.4% |

The math-only samples are a different value regime. In the 2015-01-01 probe
the median was 6.3 KB, p99 was 0.69 MB, and 0.0001% of values were >= 2^32. In
the 25 collected samples the per-sample median is 42–112 KB and p99 is 52–75 MB.
Mixing the two would bundle two regimes, so the date set is narrowed to whole
years from 2019, where the leading range composition is stable (math ~4–13%,
Commons ~67–78%, small-wiki directories in between). The 2015–2018 dates were
**not** dropped because of a fetch failure. All 48 quarterly dates 2015–2026
exist upstream.

## Excluded: upstream field-2 definition change from 2025-04-01

Upstream changed what field 2 counts between 2025-01-01 and 2025-04-01 (not
documented in README.txt). Evidence (acceptance-judge measurement on the
downloaded prefixes, repair cycle 1):

- From 2019-01-01 to 2025-01-01, bytes per transfer (field 2 / field 3) of
  unchanged `/math/` PNGs is exactly constant at every quarterly boundary
  (median delta 0; p10–p90 0, except p10 −15 at 2024-07→2024-10). Field 2 is
  then the sum of response body bytes.
- At 2025-04-01 the same PNGs gain a median **+1,210 bytes per transfer**
  (p10–p90 +1,197..+1,250), consistent with per-response overhead (headers)
  now being counted.
- After that, bytes per transfer keep drifting from quarter to quarter,
  including another +754 jump at 2026-07-01.
- Zero rows and the sub-1 KB tail disappear: 0–6 rows < 1024 per sample, and
  sample minima of 816–2,020, against 20,712–39,335 rows < 1024 (3.1–5.8%) and
  68–2,484 zeros per sample before.

Dates from 2025-04-01 onward (2025-04-01 … 2026-10-01, 7 quarterly dates in
the original draft) are therefore a different generation process and are
excluded. All of them exist upstream; none failed to download. `verify.sh`
fails any sample with fewer than 1% of values < 1024, so a post-change file
cannot slip back in.

## Known biases and caveats (stated openly)

- **Alphabetical slice.** Every sample is the same alphabetical start of the
  day: favicon, math PNGs, small wikis starting with "a" (ar, az, bn, ...), and
  Commons base_names under `/wikipedia/commons/0/0x/`. It is deterministic but
  not representative of the whole day. The leading-range rule is fixed. No
  offset is chosen per file.
- **Width honesty.** uint64 is the native type of an unbounded summed byte
  counter (a Hive bigint sum), not a widening, and values do exceed 2^32. The
  share is small, though: the author-time 16 MiB probe of 2020-04-01 had
  41/682,852 (6.0e-5) rows >= 2^32. The bulk of values lie between
  1e3 and 1e8, so the upper three bytes are almost always zero. The realized
  per-sample counts, fractions, and global maximum are recorded in
  `samples.jsonl` (`count_ge_2_32`, `fraction_ge_2_32`, `max`),
  `filtered/<id>/build_summary.json`, and the build/verify logs. Realized over
  the 25 samples: 789 of 16,735,064 values >= 2^32 (4.71e-05), 21–57 per
  sample. Rows were not cherry-picked.
- Zero-valued rows occur and are kept in place: 27,392 in total, present in
  every sample (68–2,484 per sample).
- Fields 3–25 (transfer counts and width or height drilldowns) are not
  emitted. They are small counts at another width and largely sibling
  drilldowns.

## Novelty

New source. `novelty.py --terms mediacounts upload.wikimedia "transfer bytes"`
returns no recipe, registry, ledger, or downstream family except this draft
and an unrelated Commons audio recipe that matches the host string. The
nearest Wikimedia recipes measure different quantities:
`wikimedia_pageviews_daily` (per-article daily views),
`wikimedia_clickstream_enwiki` (referer pairs), and
`wikimedia_caching2019_text_cdn_ttfb_us_u32` (per-request TTFB). An early
Strict v2 gate on the two 16 MiB probe samples returned **OK**. The nearest
family was `sec_form13f_infotable_holding_value_usd_i64` (fdist 0.174,
d_bf 5.4%, c_top3 4.2%), which is not a clone but is close on two criteria.
The production gap was −7.9%. `tor_collector_relay_extrainfo_byte_history_u64`
was at fdist 0.55.

## Realized width statistics (from stored uint64 values)

| year | values | >= 2^32 | fraction | max | max bits |
|---|---|---|---|---|---|
| 2019 | 2,726,641 | 104 | 3.81e-05 | 743,399,296,708 | 40 |
| 2020 | 2,703,961 | 142 | 5.25e-05 | 231,088,294,833 | 38 |
| 2021 | 2,671,713 | 121 | 4.53e-05 | 52,268,478,711 | 36 |
| 2022 | 2,669,384 | 123 | 4.61e-05 | 214,581,723,049 | 38 |
| 2023 | 2,676,881 | 92 | 3.44e-05 | 290,502,058,982 | 39 |
| 2024 | 2,630,400 | 150 | 5.70e-05 | 4,798,256,100,841 | 43 |
| 2025 (2025-01-01 only) | 656,084 | 57 | 8.69e-05 | 11,713,792,901,262 | 44 |
| **total** | **16,735,064** | **789** | **4.71e-05** | **11,713,792,901,262** | **44** |

Per-sample fractions range from 3.07e-05 to 8.69e-05, and every sample has at least 21
values >= 2^32. Per-sample counts are listed in `samples.jsonl` and in the verify log.

## Strict v2 similarity (final 25-sample output, measured 2026-12-23)

`zlsim.py gate` verdict **OK**, best ratio 2.960 (`zl.sparse_num`), production
gap −7.59%. Nearest is `sec_form13f_infotable_holding_value_usd_i64`:
fdist 0.1781 (threshold 0.15), d_bf 4.91% (threshold 5%), c_top3 5.03%
(threshold 10%), and its gap of −4.85% is 2.74 points from ours (threshold 3).
**Three of the four clone conditions hold.** Only fdist keeps the series from
being a clone, with a margin of 0.028. In compression terms, this family is
nearly equivalent to the SEC 13F holding values. The two differ in feature
space: the 13F values are signed USD amounts, while these are unsigned byte
totals with zeros and a sub-KB tail. Next come
`covid19_demographics_population_i64` (fdist 0.28, d_bf 27%) and
`tor_collector_relay_extrainfo_byte_history_u64` (fdist 0.73).

For comparison, the pre-repair 32-sample output (with the 2025-04..2026-10
dates) measured fdist 0.1845 and d_bf 5.15%. Dropping those dates moved the
series slightly closer to the 13F family.

## Pins

`scripts/resources.tsv` pins each date's total size, ETag, and Last-Modified,
all from HEAD requests on 2026-12-22. The ETag is nginx `hex(mtime)-hex(size)`,
and files are written once. The prefix SHA-256 is pinned for all 25 files:
2020-04-01 from an author-time probe, and the other 24 copied from
the first download run's `downloads/<id>/prefix_sha256.tsv` (2026-12-22) into
`resources.tsv` and `manifest.toml`. download.sh, build and verify enforce
every pin.

## Files

- `download.sh`: documents plus the 25 ranged prefixes, with validation
- `build.sh` → `scripts/mediacounts.py build`
- `verify.sh` → `scripts/mediacounts.py verify`
- `scripts/resources.tsv`: the pinned date list
