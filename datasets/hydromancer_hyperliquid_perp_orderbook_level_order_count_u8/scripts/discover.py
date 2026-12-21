"""Re-resolve the pinned inputs of hydromancer_hyperliquid_perp_orderbook_level_order_count_u8.

Metadata only (documentation of how resources.tsv was produced; not run by
download.sh). Uses curl for all network I/O:
  1. HF tree API at the pinned revision for orderbooks_perps/ (365 daily files,
     2025-12-15 .. 2026-12-14)
  2. drops the first file (2025-12-15: the archive starts at 01:04 UTC, so every
     market has only 1,376 snapshots) and picks N evenly spaced days among the
     remaining 364 (2025-12-16 .. 2026-12-14), index round(k * (364 - 1) / (N - 1))
  3. for each, range-GETs the file tail, parses the parquet footer and records
     size, xet hash, LFS sha256, footer length and sha256, num_rows, row-group
     count and the byte total of the coin, dex, time, bids.list.element.n and
     asks.list.element.n column chunks.

Usage (from a scratch directory):
  python3 -I discover.py --rev <commit> --days 14 --out resources.tsv
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlobpq  # noqa: E402

REPO = "Hydromancer/hyperliquid-reservoir"
FOLDER = "orderbooks_perps"
COLUMNS = ["coin", "dex", "time", "bids.list.element.n", "asks.list.element.n"]


def curl(args):
    return subprocess.run(["curl", "-sfL", "--retry", "5", *args], check=True, capture_output=True).stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", required=True)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    tree = json.loads(curl([f"https://huggingface.co/api/datasets/{REPO}/tree/{a.rev}/{FOLDER}"]))
    tree = sorted((e for e in tree if e["type"] == "file"), key=lambda e: e["path"])
    n_all = len(tree)
    if not tree[0]["path"].endswith("_2025-12-15.parquet"):
        raise SystemExit("unexpected first file " + tree[0]["path"])
    tree = tree[1:]  # partial first day of the archive
    n = len(tree)
    sel = sorted({round(k * (n - 1) / (a.days - 1)) for k in range(a.days)})
    lines = ["#date\tpath\tsize\txet_hash\tlfs_sha256\tfooter_len\tfooter_sha256\tnum_rows\trow_groups\tchunk_bytes"]
    for i in sel:
        e = tree[i]
        path = e["path"]
        date = path[-18:-8]
        url = f"https://huggingface.co/datasets/{REPO}/resolve/{a.rev}/{path}"
        tail = curl(["-r", "-65536", url])
        flen = hlobpq.footer_length(tail[-8:])
        footer = tail[-(flen + 8):]
        meta = hlobpq.read_footer(footer)
        cbytes = sum(c["length"] for col in COLUMNS for _, c in hlobpq.column_chunks(meta, col))
        lines.append("\t".join(map(str, [
            date, path, e["size"], e["xetHash"], e["lfs"]["oid"], flen,
            hashlib.sha256(footer).hexdigest(), meta[3], len(meta[4]), cbytes,
        ])))
        print(lines[-1], file=sys.stderr)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(f"# HF {REPO} revision {a.rev}, {n_all} days in {FOLDER}; first (partial) day skipped; {len(sel)} evenly spaced over the other {n}\n")
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
