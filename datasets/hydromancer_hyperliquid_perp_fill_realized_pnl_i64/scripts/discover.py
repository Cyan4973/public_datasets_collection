"""Re-resolve the pinned inputs of hydromancer_hyperliquid_perp_fill_realized_pnl_i64.

Metadata only (documentation of how resources.tsv was produced; not run by
download.sh). Uses curl for all network I/O:
  1. HF tree API at the pinned revision for fills_perp/hyperliquid/ (392 days)
  2. picks N evenly spaced days, index round(k * (n_days - 1) / (N - 1))
  3. for each, range-GETs the file tail, parses the parquet footer and records
     size, xet hash, LFS sha256, footer length and sha256, num_rows, row-group
     count and the byte total of the realized_pnl column chunks.

Usage (from a scratch directory):
  python3 -I discover.py --rev <commit> --days 20 --out resources.tsv
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlpq  # noqa: E402

REPO = "Hydromancer/hyperliquid-reservoir"
FOLDER = "fills_perp/hyperliquid"
COLUMN = "realized_pnl"


def curl(args):
    return subprocess.run(["curl", "-sfL", "--retry", "5", *args], check=True, capture_output=True).stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", required=True)
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    tree = json.loads(curl([f"https://huggingface.co/api/datasets/{REPO}/tree/{a.rev}/{FOLDER}"]))
    tree = sorted((e for e in tree if e["type"] == "file"), key=lambda e: e["path"])
    n = len(tree)
    sel = sorted({round(k * (n - 1) / (a.days - 1)) for k in range(a.days)})
    lines = ["#date\tpath\tsize\txet_hash\tlfs_sha256\tfooter_len\tfooter_sha256\tnum_rows\trow_groups\tchunk_bytes"]
    for i in sel:
        e = tree[i]
        path = e["path"]
        date = path[-18:-8]
        url = f"https://huggingface.co/datasets/{REPO}/resolve/{a.rev}/{path}"
        tail = curl(["-r", "-262144", url])
        flen = hlpq.footer_length(tail[-8:])
        footer = tail[-(flen + 8):]
        meta = hlpq.read_footer(footer)
        chunks = hlpq.column_chunks(meta, COLUMN)
        lines.append("\t".join(map(str, [
            date, path, e["size"], e["xetHash"], e["lfs"]["oid"], flen,
            hashlib.sha256(footer).hexdigest(), meta[3], len(meta[4]),
            sum(c["length"] for _, c in chunks),
        ])))
        print(lines[-1], file=sys.stderr)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(f"# HF {REPO} revision {a.rev}, {n} days in {FOLDER}, {len(sel)} evenly spaced\n")
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
