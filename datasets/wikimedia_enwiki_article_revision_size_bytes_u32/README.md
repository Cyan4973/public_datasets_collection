# English Wikipedia article revision sizes (bytes, uint32)

MediaWiki `rev_len`, the size in bytes of an article's wikitext recorded
after each saved edit, for every revision of 1,000 heavily edited
main-namespace English Wikipedia articles, from page creation to the fixed
cutoff `2026-12-01T00:00:00Z`. `rev_len` is MediaWiki's native per-revision
page-size measurement. Wikimedia Analytics publishes the same value as
`revision_text_bytes` in the CC0 `mediawiki_history` dataset. It is not a
string length computed here: no article text is fetched. There is one sample
per kept article, holding the raw byte sizes in chronological order as
little-endian `uint32`.

Each sample is a time series of the article's growth, a stepwise integer
walk:

- small additions and trims of tens of bytes;
- plateaus where minor edits leave the size unchanged (4–16% equal
  consecutive values on probe pages);
- blanking or vandalism drops followed by exact reverts to an earlier size
  (8–24% lag-2 exact repeats on probe pages);
- large section additions, splits and rewrites.

Values run from 0 (a blanked page) to several hundred KB (718 KB maximum on
the probe pages), so they use 3 of the 4 bytes.

## Source and selection

- API: `https://en.wikipedia.org/w/api.php`, `action=query&prop=revisions&pageids=<id>&rvprop=size|timestamp&rvlimit=500&rvdir=newer&rvend=2026-12-01T00:00:00Z&format=json&formatversion=2&maxlag=5`. The script follows `continue.rvcontinue` until the response is `batchcomplete` with no `continue`. Pages are addressed by `pageids`, not titles, so renames do not matter.
- Selection comes from `Special:MostRevisions`
  (`list=querypage&qppage=Mostrevisions`). The list is cached
  (`2026-12-11T03:31:00Z`) and holds 5,000 ns-0 entries with 60,708 down to
  6,141 revisions. Every 5th entry is taken (ranks 1, 6, …, 4996), resolved
  to page ids with `prop=info`, and pinned in `scripts/pages.tsv` (1,000 rows,
  SHA-256 checked by `download.sh` and the verifier). `discover.sh` and
  `scripts/discover_pin.py` document how the list was made (run 2026-12-24);
  they are not part of the download path, so the recipe does not depend on
  the cached list, which changes over time. No selected entry was missing, a
  redirect or outside ns 0.
- The pinned Mostrevisions counts sum to 9,274,346 revisions, which take
  19,050 requests at 500 revisions each. 64 of the titles are "List of …"
  articles. They follow the same size-after-save process and are kept.
- The ranked list is used only to choose articles and to order the exclusion
  rules. Values are never ranked, truncated or filtered within an article.

## Relation to the dewiki recipe

The accepted `wikimedia_dewiki_article_revision_timestamp_s_u32` also uses
MediaWiki revision histories, but it is a different family:

- **Different wiki:** German, not English Wikipedia.
- **Different quantity:** save timestamps, an event-time point process,
  rather than page byte sizes, a bounded stepwise walk with exact-revert
  motifs. The dewiki recipe never requested sizes.
- **Disjoint bytes.**

Timestamps are fetched here only to validate the continuation chain and to
run the copied-history check; they are never emitted. Revision ids,
timestamps and size deltas are not part of the primary payload.

## License

Only sizes (plus timestamps for validation) are fetched: no text, user names
or comments. The Wikimedia dumps legal page
(https://dumps.wikimedia.org/legal.html) says "all information on Wikimedia
projects may be freely shared, copied, remixed, and used for any purpose
(including commercial purposes!) in perpetuity" and "All Analytics datasets
are available under the Creative Commons Zero (CC0) public domain dedication,
unless otherwise specified". The same per-revision byte sizes are published as
`revision_text_bytes` in the CC0 Analytics `mediawiki_history` dataset
(https://dumps.wikimedia.org/other/mediawiki_history/readme.html). The API is
used because it fetches only the selected pages (about 470 MB), where the
enwiki history dump runs to tens of GB.

## Scripts

- `download.sh` makes about 19,050 strictly serial requests with a
  descriptive User-Agent and `maxlag=5`.
  - **Rounds.** The requests are issued in rounds. Each round is one curl
    process that performs up to 50 requests one after another (no
    `--parallel`), each for the next 500 revisions of a different pinned
    page. Reusing the HTTPS connection cuts the per-request cost from about
    1.2 s to about 0.55 s, so the run takes about 3 h instead of about 7 h.
    `scripts/fetch_round.py` plans each round (it writes a curl `-K` config
    of url/output pairs) and checks every response; Python never opens a
    network connection.
  - **Retries.** maxlag, ratelimited, readonly, internal DB errors and HTTP
    responses other than 200 leave the page's position unchanged, so the
    next round retries it. Throttled rounds back off for 10–120 s.
  - **Fatal errors.** Any other API error, warnings, a missing, invalid,
    wrong-id or non-ns-0 page, absent revisions, an implausible size, or a
    batch that does not start at the `rvcontinue` timestamp.
  - **Storage and resume.** Each response is appended to
    `histories/<pageid>.jsonl.part`. When the chain completes, the whole
    file is re-validated by `scripts/validate_page.py` and renamed to
    `<pageid>.jsonl`. Validation requires every non-final batch to hold
    exactly 500 revisions, the next batch to start at the `rvcontinue`
    timestamp, timestamps never to decrease and to lie in [2001-01-01,
    cutoff], sizes to lie in [0, 16 MiB], and at least 1,000 sizes per page.
    A re-run resumes every page at its last stored `rvcontinue`, and a
    partial trailing line left by an interruption is trimmed.
  - **Inventory.** Finally the script writes `page_inventory.jsonl`, which
    compares each page's count with its pinned Mostrevisions value
    (tolerance [0.70·v, v+50]; the value was cached 10 days after the
    cutoff). A count outside the tolerance is reported, not fatal.
- `build.sh` → `scripts/build_samples.py` reads `revisions[].size` and writes
  `samples/<id>/rev_size_bytes_u32/r<rank>_p<pageid>.bin` in API order with
  `array('I').tobytes()`. It applies the two exclusion rules (below), writes
  only kept samples and index rows, and emits `filtered/<id>/build_stats.json`
  with the dropped pages and the per-page counts, mode share and overlap.
- `verify.sh` → `scripts/verify_samples.py` is an independent
  re-derivation:
  - It re-parses the raw responses, packs with `struct '<I'`, and compares
    every sample byte for byte.
  - It re-checks chain integrity, timestamp order and range, size range, and
    the floor of 1,000 values per page.
  - It recomputes both exclusion rules, using identity keys built from Unix
    seconds parsed with `datetime`. The kept pages must equal the index
    exactly, and every pinned page must be kept or dropped exactly as
    `build_stats.json` records.
  - It rejects degenerate samples: fewer than 100 distinct values, a most
    frequent value covering 50% or more of the sample, or a maximum below
    1,000 bytes.
  - It checks the index fields, min/max, sha256, uniqueness, the pinned-list
    SHA-256 and the manifest totals.

## Policies

- Page ids are pinned in `scripts/pages.tsv`. Two deterministic sample-level
  exclusion rules are applied at build time in ascending Mostrevisions rank,
  using the per-revision identity key (timestamp, size). A page is kept whole
  or dropped whole, and values inside a kept sample are never edited.
  1. `repeated_import`: drop the page if more than 5% of consecutive keys are
     equal, which means the same imported edits are stored more than once.
  2. `copied_history`: keep a running set U of the keys of all already-kept
     pages. Drop a page if at least 20% of its distinct keys are already in
     U, which means its history was imported or copied from another kept
     article. Otherwise keep it and add its keys to U.
- A revision without a `size` key is skipped and counted
  (`revisions_without_size`). Text-deleted revisions still expose their size
  and are kept.
- Size 0 (a blanked page) is a real value and is kept.
- Equal consecutive sizes (minor edits that leave the size unchanged) are
  legal and kept.
- No delta coding or other transform is applied: the raw sizes are emitted.

## Pre-download evidence (2026-12-24)

- 11 probe pages (ranks 6, 491, 991, 1991, 2491, 3491, 3991, 4491, 4986,
  4991, 4996), 122,059 revisions. No revision lacked a size. Mode share was
  at most 0.6% in any page, there were 3,809–34,049 distinct values per page,
  and the probes averaged 50.5 bytes of JSON per revision.
- An early Strict v2 run (`zlsim.py gate`) on those 11 samples returned
  verdict OK with no fill or interleave warning. The nearest families were
  `mb_reference_counts_i32` at fdist 0.347 and the CTDPF temperature ADC
  counts at fdist 0.357, neither of them a clone. The production gap was
  −2.7%.
- A 3-page end-to-end test (download with an interruption and resume, then
  build and verify) passed. Synthetic copied and repeated-import pages were
  dropped by the matching rule, and tampered samples and tampered drop
  records were rejected by the verifier.

## Realized build (2026-12-24)

- Download: 19,045 API responses, 468.7 MB of JSONL, 10,729 s. All 1,000
  pages are complete, 0 revisions lacked a size, and every page count was
  within the tolerance of its pinned Mostrevisions value.
- Build: 0 pages dropped by `repeated_import` and 0 by `copied_history`, so
  there are 1,000 samples with 9,270,510 values (37,082,040 bytes) and a
  median of 8,058 values per sample. The data has 11,376 zero sizes (blanked
  pages), all kept. No single value reaches more than 5.5% of any sample.
- Outliers: the largest values are single vandalism spikes from before
  MediaWiki capped page size at 2 MiB, e.g. 5,445,562 bytes in one revision of
  "Good Charlotte" and 4,912,335 in "Piracy". They are kept as recorded.
- Checks: verify.sh passes, gate.py passes with no warnings, and Strict v2
  gives verdict OK. The nearest family is mb_reference_counts_i32 at
  fdist 0.355 and d_bf 0.196, not a clone, with no fill or interleave warning.
