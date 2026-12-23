"""Shared constants for the dewiki revision-timestamp recipe (stdlib only)."""
import calendar

DATASET_ID = "wikimedia_dewiki_article_revision_timestamp_s_u32"
SERIES_ID = "rev_timestamp_s_u32"
CUTOFF_ISO = "2026-12-01T00:00:00Z"
CUTOFF_S = calendar.timegm((2026, 12, 1, 0, 0, 0))  # 1796083200
# Sanity lower bound: 2001-01-01T00:00:00Z (German Wikipedia began in 2001;
# transwiki imports from enwiki cannot predate 2001-01-15).
MIN_S = calendar.timegm((2001, 1, 1, 0, 0, 0))  # 978307200
MIN_VALUES_PER_PAGE = 1000
# Pinned-count tolerance: the Mostrevisions value was cached 2026-12-11,
# after the cutoff, so fetched counts should be <= value; deletions,
# suppressions and the 10 extra days lower them.
COUNT_UPPER_SLACK = 50
COUNT_LOWER_RATIO = 0.70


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
# Sample-level exclusion rules (applied in ascending Mostrevisions rank).
# repeated_import: drop if (#i with v[i] == v[i-1]) / n > this.
MAX_EQUAL_CONSECUTIVE_FRAC = 0.05
# copied_history: drop if |set(v) & union(kept so far)| / |set(v)| >= this.
MAX_COPIED_OVERLAP_FRAC = 0.20
