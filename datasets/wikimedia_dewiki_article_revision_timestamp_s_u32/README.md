# German Wikipedia article revision timestamps (Unix seconds, uint32)

The save time (MediaWiki `rev_timestamp`, UTC, 1-second resolution) of every
revision of 2,326 heavily edited main-namespace German Wikipedia articles, from
page creation to the fixed cutoff `2026-12-01T00:00:00Z`. Each article's
history is a bursty, multi-regime edit-event point process (human edits, bot
passes, edit wars, quiet years). There is one sample per kept article: the raw
Unix seconds in chronological order, little-endian `uint32`. 2,500 page ids are
pinned; 174 of them are excluded whole by two documented, deterministic
sample-level rules because their histories are repeated or copied imports (see
Policies).

## Source and selection

- API: `https://de.wikipedia.org/w/api.php`, `action=query&prop=revisions&pageids=<id>&rvprop=timestamp&rvlimit=500&rvdir=newer&rvend=2026-12-01T00:00:00Z&format=json&formatversion=2&maxlag=5`, following `continue.rvcontinue` until the response is `batchcomplete` with no `continue`.
- Selection: `Special:MostRevisions` (`list=querypage&qppage=Mostrevisions`).
  The list is cached (`2026-12-11T01:33:19Z`) and holds 5,000 ns-0 entries
  with 19,573 down to 1,593 revisions. Every 2nd entry is taken (ranks 1, 3,
  …, 4999), resolved to page ids with `prop=info`, and pinned in
  `scripts/pages.tsv` (SHA-256 checked by `download.sh`). `discover.sh` and
  `scripts/discover_pin.py` document how the list was made; they are not part
  of the download path. No selected entry was missing, a redirect or outside
  ns 0.
- The ranked list is used only to choose articles and to order the exclusion
  rules. Values are never ranked, truncated or filtered within an article.

## License

Only timestamps are fetched: no text, user names or comments. The Wikimedia
dumps legal page (https://dumps.wikimedia.org/legal.html) says "all
information on Wikimedia projects may be freely shared, copied, remixed, and
used for any purpose (including commercial purposes!) in perpetuity" and "All
Analytics datasets are available under the Creative Commons Zero (CC0) public
domain dedication, unless otherwise specified". The same per-revision event
timestamps are published in the CC0 Analytics `mediawiki_history` dataset
(dewiki, partitioned yearly). The API is used because it fetches only the
timestamps of the selected pages (about 245 MB), where the full dewiki history
dump runs to many GB.

## Scripts

- `download.sh`: serial curl requests (about 15,600, a 0.1 s pause, a
  descriptive User-Agent, `maxlag=5` with `Retry-After` back-off, retry on
  429/5xx). It stores one `histories/<pageid>.jsonl` per article, one raw
  response per line, written to `.part` and renamed only after validation.
  Re-runs resume per page. Each response is checked by
  `scripts/check_response.py`: error JSON, warnings, missing, invalid,
  wrong-id or non-ns-0 pages, missing revisions and malformed continuation
  are fatal, while maxlag and ratelimited are retried. Each page is then
  checked by `scripts/validate_page.py`: every non-final batch holds exactly
  500 revisions, the next batch starts at the `rvcontinue` timestamp, the
  last batch is `batchcomplete`, timestamps never decrease, and they lie in
  [2001-01-01, cutoff] with at least 1,000 of them. Counts are compared with
  the pinned Mostrevisions value, tolerance [0.70·v, v+50]; the value was
  cached 10 days after the cutoff. A count outside the tolerance is reported
  in `page_inventory.jsonl`, not treated as fatal.
- `build.sh` → `scripts/build_samples.py`: `calendar.timegm` on each
  `YYYY-MM-DDTHH:MM:SSZ`, writing
  `samples/<id>/rev_timestamp_s_u32/r<rank>_p<pageid>.bin` in API order. It
  applies the two exclusion rules (below), writes only kept samples and index
  rows, and emits `filtered/<id>/build_stats.json` (every dropped page with
  rank, pageid, title, rule, fraction and, for `copied_history`, the kept page
  with the largest overlap; per-page hidden-timestamp and equal-consecutive
  counts).
- `verify.sh` → `scripts/verify_samples.py`: an independent re-derivation with
  `datetime.fromisoformat` that compares every sample byte for byte and
  re-checks chain integrity, order, range and the ≥1,000-value floor. It
  recomputes both exclusion rules from the raw JSONL independently (same rank
  order, thresholds and union logic), requires the kept page ids to equal the
  index exactly and every pinned page to be kept or dropped exactly as
  `build_stats.json` records (rule, fraction, max-overlap reference). Per
  sample it requires ≥90% distinct values, ≤5% equal-consecutive values and a
  span of at least 30 days (the shortest real histories are 2026
  current-events articles: "Timmy (Buckelwal)" 212 days, "Verlauf des
  Irankrieges im April 2026" 252 days). It also checks index fields, min/max,
  sha256, uniqueness and the manifest totals.

## Policies

- Page ids are pinned in `scripts/pages.tsv` (2,500 rows). Two deterministic
  sample-level exclusion rules are applied at build time in ascending
  Mostrevisions rank. A page is either kept whole or dropped whole; values
  inside a kept sample are never edited. Dropped pages remain in `pages.tsv`
  and are excluded only by these rules.
  1. `repeated_import`: let eq be the number of i with v[i] == v[i-1]. Drop the
     page if eq / n > 0.05. Such pages carry repeated history imports
     (Versionsimport): the same imported edits stored 2–3 times under
     distinct revids that share the original `rev_timestamp` (e.g. "My Little
     Pony – Der Film", whose July 2016 enwiki sandbox history was imported
     three times, revids 169796226 / 169797101 / 169800675 all at
     2016-07-13T22:33:51Z). This rule drops 12 pages (eq fraction
     0.066–0.525): My Little Pony – Der Film, Merry Xmas Everybody,
     Chatham-Kent, Helium-3, Rockstar (Nickelback-Lied), Israel, Bier,
     Massaker von Porzûs, Italien, Take a Bow (Rihanna-Lied), Jena,
     Unofficial Football World Championships.
  2. `copied_history`: for pages that survive rule 1, in rank order, keep a
     running set U of the timestamps of all already-kept pages. Let S be the
     page's set of timestamps. Drop the page if |S ∩ U| / |S| ≥ 0.20;
     otherwise keep it and set U ← U ∪ S. This removes dewiki history imports
     made when articles are split, which copy the parent's edit history into
     each child (e.g. Germany's Next Topmodel/Staffel 4/8/10/12 against the
     kept Staffel 11; five "Chronik des Kriegs in Nahost, …" month pages
     against the kept "Chronik des Kriegs in Nahost seit 2023";
     "Architektur in Königsberg (1327–1700)" and "(1919–1945)" against the
     kept "(1871–1918)"; "Verlauf des Irankrieges im Mai 2026" against the
     kept April page). This rule
     drops 162 pages, with overlap 0.31–1.00 (112 of them ≥ 0.90). Among kept
     pages the highest overlap with earlier kept pages is 0.183
     ("Flüchtlingskrise in Europa 2015/2016"), then 0.109.
- Equal consecutive timestamps inside a kept sample (mostly two saves in the
  same second) are legal and kept: 1,043 of 6,003,851 values (0.017%), at
  most 4.9% in any sample. After the rules the lowest distinct-value fraction
  of any sample is 0.951.
- A revision without a `timestamp` key (timestamp suppression) is skipped and
  counted. Text-, user- or comment-hidden revisions still have timestamps and
  are kept.
- No delta coding or other transform is applied: the raw timestamps are
  emitted.

## Realized scale (build 2026-12-23, after the exclusion rules)

- 2,500 pinned pages; 12 dropped by `repeated_import` and 162 by
  `copied_history`. 2,326 samples, 6,003,851 values, 24,015,404 bytes.
- Median 2,164 values per sample. Values span 990,074,747 (2001-05) to
  1,796,083,071 (just before the cutoff). 81% of kept articles were created
  in 2001–2005.
- No revision lacked a timestamp, and no page count fell outside the
  download tolerance. The pinned Mostrevisions counts of all 2,500 pages sum
  to 6,545,042, against 6,542,382 values fetched before the exclusions.
- The download was 244,303,793 bytes of JSON in 14,347 requests and took
  about 2.9 h.
