# English Wikipedia article revision sizes (uint32): development report

## Outcome

Accepted `wikimedia_enwiki_article_revision_size_bytes_u32` on first review, with no repair cycles.

The family holds the size trajectory of collaboratively edited documents. Each sample is the MediaWiki `rev_len` (the page's wikitext size in bytes after a save) for every revision of one heavily edited English Wikipedia article, from page creation to a fixed cutoff.

The series is a stepwise integer walk:
- small additions and trims of tens of bytes;
- plateaus where minor edits leave the size unchanged;
- blanking or vandalism drops followed by exact reverts;
- large section additions, splits and rewrites.

No local, downstream or registry family holds wiki revision sizes. The only MediaWiki revision-history recipe, `wikimedia_dewiki_article_revision_timestamp_s_u32`, holds save timestamps from another wiki and never requested sizes. Wikimedia is already a source in the corpus, so the novelty kind is `new_quantity`.

## Source and rights

- **API:** `https://en.wikipedia.org/w/api.php`, `prop=revisions&rvprop=size|timestamp&rvlimit=500&rvdir=newer&rvend=2026-12-01T00:00:00Z&formatversion=2&maxlag=5`. Requests are addressed by `pageids`, anonymous, strictly serial (rounds of up to 50 keep-alive transfers in one curl process), with a descriptive User-Agent, following `rvcontinue`.
- **Selection:** every 5th entry (ranks 1, 6, …, 4996) of enwiki `Special:MostRevisions`, cached 2026-12-11T03:31:00Z. The list has 5,000 ns-0 entries with 60,708 down to 6,141 revisions. Titles were resolved to page ids and pinned in `scripts/pages.tsv`: 1,000 rows, SHA-256 `920063a58becb1159fd3f4667e1cb26b87f6e3052b77d638bac63e6ea5e00717`. No selected entry was missing, a redirect, or outside ns 0.
- **Download:** 19,045 responses in 10,729 s, 468,685,004 bytes of JSONL. All 1,000 chains are complete, 0 revisions lack a size, and 0 pages fall outside the count tolerance ([0.70·v, v+50]).
- **Rights:**
  - The Wikimedia legal page says "all information on Wikimedia projects may be freely shared, copied, remixed, and used for any purpose" and "All Analytics datasets are available under the Creative Commons Zero (CC0) public domain dedication".
  - The Analytics `mediawiki_history` readme states CC0 and lists enwiki among its monthly partitions. That dataset publishes the same per-revision byte length as `revision_text_bytes`.
  - Only sizes and timestamps are fetched: no article text (CC BY-SA), user names or comments. There is no personal data.

## Shape and conversion

- **Natural record:** one article's complete revision history up to the cutoff. One sample per article, named `r<rank>_p<pageid>.bin`.
- **Conversion:** the JSON integer `revisions[].size` is written unchanged as little-endian uint32 in API order (by rev_timestamp, then rev_id). There is no delta coding, sorting or truncation. Size 0 (a blanked page) and equal consecutive sizes are real and kept. Timestamps are used only for chain validation and the copied-history rule, and are not emitted.
- **Exclusion rules:** applied whole-sample in ascending Mostrevisions rank, on (timestamp, size) identity keys. Both rules carry over from the dewiki recipe.
  - `repeated_import`: drop a page if more than 5% of consecutive keys are equal.
  - `copied_history`: drop a page if at least 20% of its distinct keys already occur in earlier kept pages.
  - Realized: 0 pages dropped by either rule. Enwiki history merges move revisions rather than copy them, and a 12-gram scan by the judge confirms that no history is shared across samples.

## Accepted output

| Item | Value |
|---|---|
| Pinned pages | 1,000 |
| Excluded | 0 repeated_import, 0 copied_history |
| Primary samples | 1,000 |
| Primary values | 9,270,510 |
| Primary bytes | 37,082,040 |
| Minimum sample | 6,144 values (Entertainment Software Rating Board) |
| Quartile sample sizes | 6,912 / 8,056 (median) / 10,132 values |
| Maximum sample | 60,683 values (List of WWE personnel) |
| Value range | 0 to 5,445,562 bytes (typically 2^13 to 2^19) |
| Values ≥ 65,536 | 48.6% |
| Zero sizes (blankings) | 11,376 (0.12%) |
| Equal-consecutive values | 8.4% |
| Lag-2 exact reverts | 14.0% |
| Max / median per-sample mode share | 5.48% / 0.23% |
| Aggregate decoded SHA-256 (index order) | `09f03ac7f6ccafc0e3d84688a7511030a7ed36ac3943b658d361f10094b7760e` |

- **Strict v2:** OK. Best bruteforce ratio 3.4234 (`zl.range_pack`), Transformer gap -4.28%.
- **Nearest neighbour:** `tr_ood:mb_reference_counts_i32` (fdist 0.3545, d_bf 0.196, c_top3 0.242), not a clone. There are no redundant-series, sibling, fill or interleave warnings.

## Judge checks

- **Mechanics and reproducibility:**
  - `gate.py`: PASS, no warnings.
  - `verify.sh`: run by me, OK (38.8 s). It re-parses every raw history independently (`datetime`, `struct '<I'`), compares bytes exactly, recomputes both exclusion rules (kept set = index in rank order), and checks chains, index fields, sha256 and manifest totals.
  - `build.sh` reads only `pages.tsv` and the local histories.
- **Bytes:** I decoded 9 samples (ranks 1, 6, 251, 1001, 1666, 2501, 3331, 4001, 4996) with `struct`.
  - Medians of absolute steps run from 18 to 49 bytes, with p90 steps from 276 to 3,479 bytes, and the growth trajectories are plausible.
  - Half of all values exceed the uint16 range, so the width is honest.
  - The largest values are rare pre-2 MiB-cap spikes (Good Charlotte 5,445,562; Piracy 4,912,335; World War I 2,716,074), real and kept.
  - The least diverse samples (List of NBA career scoring leaders, distinct fraction 0.25; List of most-viewed YouTube videos) show genuine stat-update toggling, not fill.
- **Duplication:** a hash-sampled 12-gram scan (grams with at least 4 distinct values) found 0 shared grams across all 1,000 samples. Three random samples (Two and a Half Men, Kristen Stewart, The Godfather) match raw `revisions[].size` exactly.
- **Proxy question:** `rev_len` is a stored MediaWiki column published by WMF Analytics, not a text length computed here. Each sample is the growth time series of one document. This is an object-size measurement in the same class as the accepted read-length, HTTP response size, coded frame size and blob-bytes families, not a per-record catalog text-length helper.
- **Rights:** I opened `dumps.wikimedia.org/legal.html` (any-purpose and Analytics CC0 sentences confirmed) and the `mediawiki_history` readme (CC0, enwiki included). No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` found only clickstream, Spoken Wikipedia and the dewiki timestamp recipe.
  - `--type`, `--instrument` and `--archive` each have 0 matches, and nothing matches downstream (registry or `transformer/source_data/le-u32`).
  - `novelty.py --url` crashed inside the tool on an existing recipe URL (Invalid IPv6 URL). A manual grep found no manifest under `datasets/` referencing `en.wikipedia.org` or `rev_len`.
