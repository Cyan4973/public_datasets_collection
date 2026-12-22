"""Resolve and pin the daily Bitcoin transactions partitions used by this recipe.

Run manually (metadata only: one S3 ListObjectsV2 page and two small range GETs
of the parquet footer per date). Network I/O is done with curl, Python only
parses what curl returns. Writes resources.tsv:

  date key size etag footer_len footer_sha256 num_rows num_row_groups chunk_bytes

Selection rule (fixed before looking at any values): every third UTC day of
calendar 2025 starting 2025-01-01 (day-of-year 1, 4, 7, ..., 364), i.e. 122
dates. A date whose prefix does not hold exactly one non-empty
*.snappy.parquet object is a hard error (the rule is not silently thinned).

usage: python3 -I discover.py <out.tsv>
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btcpq  # noqa: E402

BUCKET = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/"
PREFIX = "v1.0/btc/transactions/date%3D"
COLUMNS = ["block_number", "index", "virtual_size"]


def curl(url, rng=None):
    args = ["curl", "--fail", "--silent", "--show-error", "--max-time", "120", "--retry", "5"]
    if rng:
        args += ["--range", rng]
    return subprocess.run(args + [url], capture_output=True, check=True).stdout


def dates():
    d = datetime.date(2025, 1, 1)
    while d.year == 2025:
        yield d.isoformat()
        d += datetime.timedelta(days=3)


def main():
    out = sys.argv[1]
    rows = []
    for date in dates():
        xml = curl(f"{BUCKET}?list-type=2&prefix={PREFIX}{date}/").decode()
        objs = re.findall(r"<Key>([^<]+)</Key>.*?<ETag>([^<]+)</ETag>.*?<Size>(\d+)</Size>", xml)
        objs = [(k, e.replace("&quot;", "").strip('"'), int(s)) for k, e, s in objs if int(s) > 0]
        if len(objs) != 1 or not objs[0][0].endswith(".snappy.parquet"):
            raise SystemExit(f"{date}: {len(objs)} non-empty objects, expected one parquet file")
        key, etag, size = objs[0]
        url = BUCKET + key
        flen = btcpq.footer_length(curl(url, "-8"))
        tail = curl(url, f"-{flen + 8}")
        meta = btcpq.read_footer(tail)
        leaves = btcpq.schema_leaves(meta)
        for c in COLUMNS:
            if leaves.get(c) != (btcpq.INT64, 1):
                raise SystemExit(f"{date}: column {c} is {leaves.get(c)}, expected optional INT64")
        rgs = btcpq.column_chunks(meta, COLUMNS)
        chunk_bytes = sum(c["length"] for _, cols in rgs for c in cols.values())
        rows.append((date, key, size, etag, flen, hashlib.sha256(tail).hexdigest(), meta[3], len(rgs), chunk_bytes))
        print(date, size, meta[3], len(rgs), chunk_bytes, file=sys.stderr, flush=True)
    with open(out, "w") as fh:
        fh.write("# date\tkey\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tchunk_bytes\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")


if __name__ == "__main__":
    main()
