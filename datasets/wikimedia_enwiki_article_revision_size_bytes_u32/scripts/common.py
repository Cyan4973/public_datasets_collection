"""Shared constants for the enwiki revision-size recipe (stdlib only)."""
import calendar

DATASET_ID = "wikimedia_enwiki_article_revision_size_bytes_u32"
SERIES_ID = "rev_size_bytes_u32"
API = "https://en.wikipedia.org/w/api.php"
CUTOFF_ISO = "2026-12-01T00:00:00Z"
CUTOFF_KEY = "20261201000000"
CUTOFF_S = calendar.timegm((2026, 12, 1, 0, 0, 0))  # 1796083200
# English Wikipedia began 2001-01-15; revisions imported from the 2001
# UseModWiki era carry 2001 timestamps.
MIN_TS_KEY = "20010101000000"
MIN_S = calendar.timegm((2001, 1, 1, 0, 0, 0))  # 978307200
PAGES_SHA256 = "920063a58becb1159fd3f4667e1cb26b87f6e3052b77d638bac63e6ea5e00717"
MIN_VALUES_PER_PAGE = 1000
# Sanity ceiling for a single revision size. $wgMaxArticleSize on enwiki is
# 2048 KiB; a value above 16 MiB would mean a parse or API problem.
MAX_SIZE_BYTES = 1 << 24
# Pinned-count tolerance: the Mostrevisions value was cached 2026-12-11,
# after the cutoff, so fetched counts should be <= value; deletions,
# suppressions and the 10 extra days lower them.
COUNT_UPPER_SLACK = 50
COUNT_LOWER_RATIO = 0.70
RVLIMIT = 500
# Sample-level exclusion rules (applied in ascending Mostrevisions rank) on
# the per-revision identity key (timestamp, size):
# repeated_import: drop if (#i with key[i] == key[i-1]) / n > this.
MAX_EQUAL_CONSECUTIVE_KEY_FRAC = 0.05
# copied_history: drop if |set(keys) & union(kept so far)| / |set(keys)| >= this.
MAX_COPIED_OVERLAP_FRAC = 0.20


def read_pages(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["rank", "pageid", "mostrevisions_value", "title"]:
            raise SystemExit(f"bad pages.tsv header {header}")
        for line in f:
            rank, pageid, value, title = line.rstrip("\n").split("\t")
            rows.append((int(rank), int(pageid), int(value), title))
    return rows


def ts_key(ts):  # "2002-10-01T22:33:58Z" -> "20021001223358"
    return ts[0:4] + ts[5:7] + ts[8:10] + ts[11:13] + ts[14:16] + ts[17:19]
