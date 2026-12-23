"""Resolve and pin the OPM EHRI Status employment snapshots used by this recipe.

Run manually (metadata only: the API file listing plus two small range GETs of
the parquet footer per file). Network I/O is done with curl; Python only
parses what curl returns. Writes resources.tsv with one row per snapshot:

  year month version filename publish_date size footer_len footer_sha256
  num_rows num_row_groups pay_chunks null_count

pay_chunks is a ';'-separated list of <start>:<length> byte ranges, one per
row group, of the annualized_adjusted_basic_pay column chunk (dictionary page
included), located by column name in the footer (the schema grows over time).
null_count is the sum of the footer's chunk statistics null_count.

Selection: the current version (API field "current": true) of the September
snapshot of every year present in the listing (2005-2026).

usage: python3 -I discover.py <out.tsv> [<listing.json>]
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import opmpq as pq  # noqa: E402

API = "https://data.opm.gov/api/v1/files/employment"
COLUMN = "annualized_adjusted_basic_pay"


def curl(url, rng=None):
    args = ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "120", "--retry", "5"]
    if rng:
        args += ["--range", rng]
    return subprocess.run(args + [url], capture_output=True, check=True).stdout


def pay_chunks(meta):
    leaves = pq.schema_leaves(meta)
    if leaves.get(COLUMN) != (pq.BYTE_ARRAY, 1):
        raise SystemExit(f"{COLUMN} is not an optional BYTE_ARRAY leaf: {leaves.get(COLUMN)}")
    out = []
    nulls = 0
    for _, cols in pq.column_chunks(meta, [COLUMN]):
        c = cols[COLUMN]
        out.append(f"{c['start']}:{c['length']}")
    for rg in meta[4]:
        for cc in rg[1]:
            md = cc[3]
            if [p.decode() for p in md[3]] == [COLUMN]:
                nulls += md.get(12, {}).get(3, 0)
    return ";".join(out), nulls


def main():
    out = sys.argv[1]
    listing = json.loads(open(sys.argv[2]).read() if len(sys.argv) > 2 else curl(API))
    chosen = sorted(
        (e for e in listing if e["current"] and e["month"] == "09"), key=lambda e: e["year"]
    )
    rows = []
    for e in chosen:
        y, m, v = e["year"], e["month"], e["version"]
        if e["filename"] != f"employment_{y}{m}_{v}":
            raise SystemExit(f"unexpected filename {e}")
        url = f"{API}/{y}/{m}/{v}/download"
        last8 = curl(url, "-8")
        flen = pq.footer_length(last8)
        tail = curl(url, f"-{flen + 8}")
        # object size from a 1-byte range (Content-Range total)
        hdr = subprocess.run(
            ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "60",
             "--range", "0-0", "--dump-header", "-", "--output", os.devnull, url],
            capture_output=True, check=True,
        ).stdout.decode()
        totals = [ln.split("/")[-1].strip() for ln in hdr.splitlines() if ln.lower().startswith("content-range:")]
        size = int(totals[-1])
        meta = pq.read_footer(tail)
        chunks, nulls = pay_chunks(meta)
        rows.append((y, m, v, e["filename"], e["publishDate"], size, flen,
                     hashlib.sha256(tail).hexdigest(), meta[3], len(meta[4]), chunks, nulls))
        print(*rows[-1], file=sys.stderr)
    with open(out, "w") as fh:
        fh.write("# year\tmonth\tversion\tfilename\tpublish_date\tsize\tfooter_len\tfooter_sha256"
                 "\tnum_rows\tnum_row_groups\tpay_chunks\tnull_count\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")


if __name__ == "__main__":
    main()
