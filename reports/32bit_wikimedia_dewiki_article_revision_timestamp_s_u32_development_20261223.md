# German Wikipedia article revision timestamps (uint32): development report

## Outcome

Accepted `wikimedia_dewiki_article_revision_timestamp_s_u32` after one repair cycle.

The family holds the save-time point process of collaborative encyclopedia editing. Each sample is the MediaWiki `rev_timestamp` of every revision of one heavily edited German Wikipedia article, from page creation to a fixed cutoff, in Unix seconds.

No local, downstream or registry family holds wiki revision event times. The existing Wikimedia recipes hold other quantities: pageviews, clickstream, CDN TTFB and spoken-article Vorbis floors. Event-time streams from other processes already exist (event cameras, photon tags, BGP, lightning), so the novelty kind is `new_quantity`.

The first judge round asked for a repair: 162 samples were dewiki history copies made on article splits, and 12 carried repeated imports of their own history. Both are now excluded by deterministic, sample-level rules.

## Source and rights

- **API:** `https://de.wikipedia.org/w/api.php`, `prop=revisions&rvprop=timestamp&rvlimit=500&rvdir=newer&rvend=2026-12-01T00:00:00Z&formatversion=2&maxlag=5`. Requests are anonymous and serial, with a descriptive User-Agent, and follow `rvcontinue`.
- **Selection:** every 2nd entry of `Special:MostRevisions`, cached 2026-12-11T01:33:19Z (5,000 ns-0 entries with 19,573 down to 1,593 revisions). Titles were resolved to page ids and pinned in `scripts/pages.tsv`: 2,500 rows, SHA-256 `81936a2f4253806104284430cf0da2250ea9a129aa61403c74a0befcc37c0a95`.
- **Download:** 244,303,793 bytes of JSON in 14,347 requests. It recorded 6,542,382 revisions, 0 without a timestamp, and 0 pages outside the count tolerance.
- **Rights:**
  - The Wikimedia legal page says "all information on Wikimedia projects may be freely shared, copied, remixed, and used for any purpose" and "All Analytics datasets are available under the Creative Commons Zero (CC0) public domain dedication".
  - The Analytics `mediawiki_history` dataset is CC0 per its readme, with dewiki partitioned yearly. It publishes these same per-revision event timestamps.
  - Only timestamps are fetched: no text, user names or comments. The data contains no personal data.

## Shape and conversion

- **Natural record:** one article's complete revision history up to the cutoff. One sample per article.
- **Conversion:** ISO-8601 `Z` timestamp to Unix seconds with `calendar.timegm`, written as little-endian uint32 in API order (by rev_timestamp, then rev_id). There is no delta coding, sorting or truncation. Equal consecutive timestamps are legal and kept.
- **Exclusion rules:** applied whole-sample in ascending Mostrevisions rank. Values inside a kept sample are never edited.
  - `repeated_import`: drop a page if the equal-consecutive fraction is above 0.05. This drops 12 pages (fractions 0.066–0.525), for example My Little Pony – Der Film, Israel, Italien and Jena.
  - `copied_history`: drop a page if at least 20% of its distinct timestamps already occur in earlier kept pages. This drops 162 pages (overlap 0.31–1.00, 112 of them at 0.90 or more), for example the Walking Dead and Futurama season pages, Chronik des Bürgerkriegs in Syrien against Syrischer Bürgerkrieg, and Krim against Referendum über den Status der Krim.
- Every dropped page is listed in `filtered/<id>/build_stats.json` with its rule, fraction and reference page.

## Accepted output

| Item | Value |
|---|---|
| Pinned pages | 2,500 |
| Excluded | 12 repeated_import, 162 copied_history |
| Primary samples | 2,326 |
| Primary values | 6,003,851 |
| Primary bytes | 24,015,404 |
| Minimum sample | 1,590 values |
| Quartile sample sizes | 1,828 / 2,164 (median) / 2,825 values |
| Maximum sample | 19,571 values (COVID-19-Pandemie in Deutschland) |
| Value range | 990,074,747 (2001-05) to 1,796,083,071 |
| Equal-consecutive values | 1,043 (0.017%) |
| Lowest distinct fraction in a sample | 0.9507 |
| Aggregate decoded SHA-256 (index order) | `1afd5a4de495b287ca1fba9d92228193fdf30e1398d71cfe2d34177f5cc17545` |

- **Strict v2:** OK. Best bruteforce ratio 1.7237 (`zl.delta_int`), Transformer gap -0.27%.
- **Nearest neighbours:** `tr_train:hic_contact_pos1_i32` (fdist 0.217, d_bf 0.186, c_top3 0.191), local Hi-C pos1 (0.218), ATLAS channel idx (0.269).

## Judge checks

- **Mechanics and reproducibility:**
  - `gate.py`: PASS, no warnings.
  - `verify.sh`: run by me, OK. It re-derives every pinned page with `datetime.fromisoformat`, compares bytes exactly, and recomputes both rules independently. Kept set = index in rank order; dropped set = `build_stats.json`.
  - Build and verify read only `pages.tsv` and the local histories.
- **Bytes:** I decoded 8 samples (ranks 1, 3, 613, 1093, 1229, 2291, 2547, 4999) with `struct`.
  - Values are real epoch seconds that use all 4 bytes, start dates are plausible, and order is non-decreasing.
  - Gaps run from 1 s to months; medians range from 487 s on COVID-19-Pandemie to about 1 day on low-activity articles.
- **Residual duplication:**
  - Across kept samples, 38,076 of 5,964,301 distinct values occur in more than one sample. The median per-sample share is 1.2%, which fits chance coincidence.
  - Only 3 partial-import pairs remain under the threshold: Flüchtlingskrise Europa/Deutschland (994 shared), the Ukraine pair (648) and the Ed Sheeran pair (120). Together that is about 0.03% of values.
  - The threshold sits in a real gap: 0.19 is the highest kept overlap and 0.31 the lowest dropped one. I spot-checked the reference pages of the lowest-overlap drops; all are genuine split siblings.
- **Rights:** I opened `dumps.wikimedia.org/legal.html` and the `mediawiki_history` readme myself and confirmed the quoted any-purpose and CC0 statements, and that dewiki is included. No credentials appear in any script.
- **Novelty:** `novelty.py` (URL plus the terms rev_timestamp, dewiki, wikipedia, mediawiki) found no comparable family. The type, instrument and archive keys each have 0 matches. Strict v2 reports no redundant series, sibling, fill or interleave warnings.
