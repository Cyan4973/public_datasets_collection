# Wikimedia Caching 2019 text-cluster CDN time-to-first-byte uint32 development

## Outcome

Accepted `wikimedia_caching2019_text_cdn_ttfb_us_u32` from the official
Wikimedia Analytics *Caching* dataset, released in November 2019 (Phabricator
T225538).

The family stores the per-request time to first byte (Varnish `time_firstbyte`)
logged at one Wikimedia text-cluster CDN cache server, which serves Wikipedia
HTML pageviews, in request-time order. No local, staging or downstream family
stores CDN or HTTP time-to-first-byte at any width. The only other
`request_latency_telemetry` member is `huawei_cloud2025_serverless_request_latency_f64`,
which has a different source, system and width. The existing Wikimedia recipes
(`wikimedia_pageviews_daily`, `wikimedia_clickstream_enwiki`) come from
unrelated dump products.

## Source and rights

- Source: <https://analytics.wikimedia.org/published/datasets/caching/2019/text/>
  `cache-t-00.gz` to `cache-t-13.gz`. Each file holds 24 consecutive hours of
  TSV with the columns `relative_unix`, `hashed_host_path_query`,
  `response_size` and `time_firstbyte`.
- Documentation: <https://wikitech.wikimedia.org/wiki/Data_Platform/Data_Lake/Traffic/Caching>
  documents `time_firstbyte` as a double, "Seconds to first byte".
- Pinned bytes: 1,715,075,532 gzip bytes. `download.sh` pins each file's
  content-length and etag, and the manifest records each file's SHA-256 (all 14
  match `download_inventory.jsonl`).
- License: CC0 1.0. <https://dumps.wikimedia.org/legal.html> says: "All
  Analytics datasets are available under the Creative Commons Zero (CC0)
  public domain dedication, unless otherwise specified." The dataset README
  and the wikitech page name no other license. This is a blanket statement for
  all Analytics datasets rather than a sentence specific to this dataset, and
  the manifest says so.
- Privacy: upstream salted and hashed host/path/query and replaced timestamps
  with offsets from a random start (residual risk Low). Neither of those
  columns is emitted.

## Shape and conversion

Each natural record is one complete published 24-hour day file. One sample is
the `time_firstbyte` column of that file, in source row order. The source
prints seconds as Java doubles with microsecond resolution (`2.11E-4`,
`0.221541`). The build computes `Decimal(token) * 10**6` under a context that
traps `Inexact`, and fails on any non-integral, negative, missing, non-finite
or ≥ 2^32 value and on any malformed row. Every value is stored as
little-endian uint32. No row is skipped. `hashed_host_path_query`,
`response_size` and `relative_unix` are not emitted. The upload cluster
(`cache-u`) is excluded because its hit-ratio regime is different. Days 14–20
are excluded to keep the output well under the 1 GB cap (all 21 days would be
about 0.87 GB).

## Accepted output

- Samples: 14 (cache-t-00 … cache-t-13)
- Primary values: 145,278,492
- Primary bytes: 581,113,968
- Smallest sample: 8,652,134 values (cache-t-13)
- Median sample: 10,357,884 values
- Largest sample: 13,464,192 values (cache-t-10)
- Per-sample minimum: 124–139 µs. Per-sample maximum: 57,935,483 to
  447,768,831 µs.
- Distinct values per sample: 544,723–674,181
- Share of values above 65535 per sample: 20.4%–28.7%
- Rows skipped: 0. Timestamp inversions: 0. Out-of-day rows: 0.
- Strict v2: STRONG. The nearest family is
  `hyperliquid_btc_l2book_level_size_price_u32` (fdist 0.415, d_bf 5.5%,
  c_top3 16.3%). best_bf is 2.96 (top op `zl.range_pack`), gap_pct is −0.64,
  and the mode share is 0.026.

## Judge checks

- `python3 tools/autocollect/gate.py staging/wikimedia_caching2019_text_cdn_ttfb_us_u32`
  passed with no warnings.
- I ran `bash staging/wikimedia_caching2019_text_cdn_ttfb_us_u32/verify.sh`:
  exit 0. All 14 samples re-derive byte-exact (SHA-256) through the independent
  integer-string parser, and the index, min/max, distinct-count, upper-byte,
  duplicate and manifest totals checks all pass. `build.sh` and the build and
  verify scripts contain no network access.
- I inspected the bytes with stdlib `array` on days 00, 06 and 13. The
  distribution has two modes: cache hits with p10 ≈ 180 µs and p50 ≈ 211–221 µs,
  and misses with p80 ≈ 0.21 s and p99 ≈ 0.78–0.89 s. Last digits are uniform
  over 0–9, and only 0.1% of values above 0.1 s end in `000`, so the
  microsecond resolution is real. No value is zero, and the most common value
  covers about 2%. 22–26% of values in these days are ≥ 2^16, so 32 bits is the
  honest width.
- I compared source rows of days 04 and 10 with the stored values:
  `2.11E-4`→211, `0.221541`→221541, `0.33584`→335840, `2.8E-4`→280.
- I fetched the license page, the dataset README and the wikitech wikitext
  myself. The CC0 statement covers Wikimedia Analytics datasets, and no other
  license is specified.
- Novelty: `novelty.py --url analytics.wikimedia.org --terms cache-t cache-u`
  found no URL match, and the only term match was the Twemcache key-size u8
  recipe, by substring. Searches for `time_firstbyte`, `ttfb` and `webrequest`
  matched nothing in `datasets/`, the registry or downstream. `novelty.py --type/--instrument/--archive`
  found one same-type member (Huawei, f64) and nothing else. `novelty.py --url`
  with a full https URL crashes on "Invalid IPv6 URL", a bug in the tool and
  not in this recipe.
- Possible objections I weighed:
  - 14 samples is below ~20, but the source offers only 21 natural day files,
    and the excluded days would push the output to about 0.87 GB, near the cap.
  - Coming from one cache server is how the source is defined, and with 145M
    requests the scope is not thin.
  - The two modes come from one serving process, not from mixed regimes.
