# Yandex Yambda-50M: per-user music listening timestamps (uint32, 5-s bins)

This recipe collects the time of every listening event in a Yandex Music
user's history. Values are uint32 seconds on the dataset's shared anonymised
clock, binned to 5 s. One sample is one user's complete chronological listen
history from the Yambda-50M sequential listens table.

- Source: <https://huggingface.co/datasets/yandex/yambda>, pinned at commit
  `4dcfdd370180347ac75f6ece07d76cac196e3da4`
- File: `sequential/50m/listens.parquet`, 426,248,769 bytes, LFS sha256
  `c07db8326739b23fd4fb0a25037304e78b2e916320ccf1b01dc904d2b1b376c7`
- Paper: arXiv:2505.22238 (Yambda-5B)
- License: Apache-2.0. The pinned `LICENSE` file reads "Copyright 2025 YANDEX
  LLC / Licensed under the Apache License, Version 2.0". The card front matter
  has `license: apache-2.0` and its License section links
  `[Apache 2.0](LICENSE)`. The API reports the dataset as not gated and not
  private.
  - Caveat: the card's Overview also says "The Yambda dataset is published
    exclusively for scientific and research purposes." The sentence sits in
    the descriptive overview, not in the LICENSE file or the License section,
    and adds no term to the Apache-2.0 grant. It is recorded in the manifest
    license notes so a reviewer can weigh it.

## What is collected

| | |
|---|---|
| file | `sequential/50m/listens.parquet` (one row per user, sorted by uid) |
| column | `timestamp` (`List[uint32]`, "Delta times, binned into 5s units") |
| sample | one user row = that user's full listen history, in order |
| samples | 9,238 user rows (built 2026-12-23; the 50M sample has 10,000 users, the file has 9,238 rows, none null or empty) |
| values | 46,467,212 listens (equals the footer num_values) |
| bytes | 185,868,848 |

There is one series, `listen_timestamp_s_u32`. It is native uint32: the
parquet INT32/UINT_32 PLAIN values are written unchanged, little-endian.

What the stream looks like (probe of the first 2 MiB, 103 users):
- Every value is a multiple of 5, and values never decrease within a user.
- Values range over 0..26,000,000 s (about 300 days, from the footer
  statistics). Most values are above 65,535, so the upper bytes are used.
- The most common deltas are 0 s (about 20%; several events fall in the same
  5-s bin), then 5 s and 10 s (skips). Track-length steps of 175–210 s come
  next. Long inactivity gaps make up the rest.
- History lengths run from 22 to 22,802 listens; the median is about 2,400.

Full build (2026-12-23): 178 v1 PLAIN pages, history lengths 6 to 27,617
(median 3,023.5), 0 constant samples, 0 skipped rows, global range
[0, 26,000,000], zero-delta fraction 0.190. The assembled chunk sha256
`53139997eacb39597cc225edd2929293e24e110ef1b9496e0eaf75908804ed84` is now
pinned in download.sh.

Excluded on purpose:
- `uid` and `item_id` are opaque ids. `is_organic` is a flag.
- `played_ratio_pct` and `track_length_seconds` are a different quantity
  and width.
- The likes, dislikes, unlikes, undislikes and multi_event files are other
  event types or mix event types.
- The flat layout holds the same events, split differently.
- The 500M and 5B scales are much larger samples of the same process; the
  50M one is enough for a bounded family.

## How it is fetched (no whole-file download)

`download.sh` fetches only these pieces through the pinned resolve URL
(`curl -L`; the signed CDN redirect is never stored):

1. The HF API record (not gated or private, license `apache-2.0`), plus
   `LICENSE` and `README.md` at the pinned revision, both checked against
   sha256 pins.
2. A HEAD request checking `x-repo-commit`, `x-linked-size` and
   `x-linked-etag` (LFS sha256 of the whole file).
3. The last 8 bytes (PAR1 magic and footer length), then the last 2,110 bytes
   (footer and trailer), checked against a sha256 pin. The Thrift
   FileMetaData is parsed, and the byte range of the
   `timestamp.list.element` column chunk comes from the footer. That range
   must also equal the pinned (37,183, 161,358,069) as a consistency check.
   The script also checks the schema leaf (INT32, UINT_32, max def 3, max
   rep 1), the codec (LZ4_RAW), the 9,238 rows, the 46,467,212 values and
   the statistics.
4. The 161,358,069-byte column chunk, in 16 MiB range pieces. Each piece must
   come back as HTTP 206 with the exact length; pieces are retried and
   survive re-runs. The assembled chunk must page-walk exactly to the footer
   value count, then decode completely under the value policy below.
   Otherwise it is deleted.

Total transfer is about 161.4 MB.

## Decode

`scripts/yambdapq.py` is a pure-stdlib reader. It is derived from the
accepted `minipq.py` of `cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32`,
with snappy replaced by an LZ4 block decoder for LZ4_RAW. It covers the
Thrift compact footer and page headers and the RLE/bit-packed hybrid levels
(repetition bit width 1, definition bit width 2). Values are PLAIN INT32.
Dictionary pages and DATA_PAGE_V2 are handled defensively. Any other codec or
value encoding raises an error. The probe found only v1 PLAIN pages.

The list is split into users wherever the repetition level is 0. A value is
present when the definition level is 3. A row with a null list (def 0) or an
empty list (def 1) is skipped and counted, never emitted. A null element
(def 2) is fatal.

`scripts/selftest_yambdapq.py` runs before every build and verify. It builds
synthetic chunks with an independent encoder: a Thrift writer, a level
writer, and a greedy LZ4 encoder, plus liblz4 when installed. It checks
96 combinations: v1, v2 and uncompressed-v2 pages, dictionary pages, codecs 0
and 7, three level-run styles, and rows with and without null/empty lists.
It also checks LZ4 round trips both ways against liblz4, and that bad
codecs, DELTA encoding, truncation, wrong counts and null elements are
rejected.

## Value policy (build and verify)

These conditions are fatal:
- a timestamp that decreases within a user
- a value that is not a multiple of 5
- a value outside the footer statistics [0, 26,000,000]
- a global min/max different from the footer statistics
- sample values plus skipped slots different from the footer `num_values`
- rows split differently from the footer `num_rows`
- more than 1% constant samples

User histories are natural records and are kept whatever their length.

`verify.sh` re-decodes the chunk, using liblz4 (an independent LZ4
implementation) when it is installed. It compares every sample
byte-for-byte, recomputes every index field (min/max, zero-delta fraction,
sha256), rejects stray or missing files, and checks the floors, the 1 GB cap
and the manifest totals.

## Outputs

- `samples/hf_yandex_yambda50m_listen_timestamp_s_u32/listen_timestamp_s_u32/user_row_<row>.bin`
- `index/hf_yandex_yambda50m_listen_timestamp_s_u32/samples.jsonl`
- `filtered/hf_yandex_yambda50m_listen_timestamp_s_u32/ingest_stats.json`
  (page kinds, skipped rows, length distribution, zero-delta fraction)

## Novelty and risks

- No Yambda or Yandex material is in `datasets/`, `attempts/dataset_status.tsv`
  or the downstream corpus.
- The nearest 32-bit families are both monotone timestamp streams:
  - `wikimedia_dewiki_article_revision_timestamp_s_u32`: Unix seconds, 1-s
    resolution, sparse edit events per article.
  - `dataverse_microsphere_prophesee_event_timestamps_u32`: dense
    microsecond event-camera times.
- Yambda adds a 5-s lattice, many zero deltas, and session steps of about
  one track duration. Whether that separates it under Strict v2 is only known
  after the build.
- The data is the behaviour of anonymised users: only relative times on an
  anonymised clock are emitted. uid is not downloaded, and samples are named
  by row index.
- The repository is live, so every URL is pinned to commit `4dcfdd37`.
