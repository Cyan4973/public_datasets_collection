"""Resolve and pin the daily Lighter trades partitions used by this recipe.

Run manually (metadata only: one S3 ListObjectsV2 page and two small range GETs
of the parquet footer per date). Network I/O is done with curl; Python only
parses what curl returns. Writes a TSV with one row per date:

  date key size etag footer_len footer_sha256 num_rows num_row_groups chunk_bytes

Selection: the 1st day of every month in [first, last] whose partition
date=YYYY-MM-DD/trades.parquet exists and is non-empty.

usage: python3 -I discover.py <first YYYY-MM> <last YYYY-MM> <out.tsv>
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lighterpq as pq  # noqa: E402
from lighter_trades import COLUMNS, check_schema  # noqa: E402

BUCKET = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/"
PREFIX = "v1.1/lighter/core/mainnet/trades/date%3D"


def curl(url, rng=None):
    args = ["curl", "--fail", "--silent", "--show-error", "--max-time", "120", "--retry", "5"]
    if rng:
        args += ["--range", rng]
    return subprocess.run(args + [url], capture_output=True, check=True).stdout


def months(first, last):
    y, m = map(int, first.split("-"))
    ly, lm = map(int, last.split("-"))
    while (y, m) <= (ly, lm):
        yield f"{y:04d}-{m:02d}-01"
        m += 1
        if m == 13:
            y, m = y + 1, 1


def main():
    first, last, out = sys.argv[1:4]
    rows = []
    for date in months(first, last):
        xml = curl(f"{BUCKET}?list-type=2&prefix={PREFIX}{date}/").decode()
        objs = re.findall(r"<Key>([^<]+)</Key>.*?<ETag>([^<]+)</ETag>.*?<Size>(\d+)</Size>", xml)
        objs = [(k, e.replace("&quot;", "").strip('"'), int(s)) for k, e, s in objs if int(s) > 0]
        if len(objs) != 1 or not objs[0][0].endswith("/trades.parquet"):
            print(f"skip {date}: {len(objs)} non-empty objects", file=sys.stderr)
            continue
        key, etag, size = objs[0]
        url = BUCKET + key
        flen = pq.footer_length(curl(url, "-8"))
        tail = curl(url, f"-{flen + 8}")
        meta = pq.read_footer(tail)
        check_schema(pq.schema_leaves(meta), date)
        rgs = pq.column_chunks(meta, COLUMNS)
        chunk_bytes = sum(c["length"] for _, cols in rgs for c in cols.values())
        rows.append((date, key, size, etag, flen, hashlib.sha256(tail).hexdigest(), meta[3], len(rgs), chunk_bytes))
        print(date, size, meta[3], len(rgs), chunk_bytes, file=sys.stderr)
    with open(out, "w") as fh:
        fh.write("# date\tkey\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tchunk_bytes\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")


if __name__ == "__main__":
    main()
