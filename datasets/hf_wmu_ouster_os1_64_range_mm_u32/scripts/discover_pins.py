"""Resolve pins.tsv from the HF tree listing and the 47 footers (discover.sh).

Inputs: the tree JSON of niro_2021 at the pinned revision and a directory of
footer suffix fetches named <path with '/' -> '__'>.tail (any suffix length
that contains the whole footer). Output: pins.tsv, one row per lidar file:

  path  file_size  lfs_sha256  footer_bytes  footer_sha256  file_rows  n_row_groups
  rg_index  rg_rows  chunk_offset  chunk_bytes  num_values  codec

Selection rule (deterministic): files are sorted by path and numbered
i = 0..46; the kept row group of file i is full_rgs[i % len(full_rgs)], where
full_rgs are the row groups holding exactly 50 scans (always the leading
ones; only the last row group of a drive's last file is short). This spreads
the 50-scan windows over each drive's timeline instead of always taking the
first 5 s of every file.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owpq  # noqa: E402

COLUMN = "range_mm.list.element"
ROW_LEN = 65536
FULL_RG = 50


def main(tree_path, tails_dir, out_path):
    tree = json.load(open(tree_path))
    files = sorted(
        (e for e in tree if e["type"] == "file" and "/lidar/scans_" in e["path"] and e["path"].endswith(".parquet")),
        key=lambda e: e["path"],
    )
    if len(files) != 47:
        raise SystemExit(f"expected 47 niro_2021 lidar parquet files, got {len(files)}")
    rows = []
    for i, e in enumerate(files):
        tail = open(os.path.join(tails_dir, e["path"].replace("/", "__") + ".tail"), "rb").read()
        meta, fbytes = owpq.read_footer(tail)
        footer = tail[-fbytes:]
        leaf = owpq.schema_leaves(meta)[COLUMN]
        if (leaf["type"], leaf["converted_type"], leaf["max_def"], leaf["max_rep"]) != (1, 13, 3, 1):
            raise SystemExit(f"{e['path']}: unexpected range_mm schema {leaf}")
        rgs = owpq.row_groups(meta)
        full = [k for k, rg in enumerate(rgs) if rg["num_rows"] == FULL_RG]
        if not full or full != list(range(len(full))):
            raise SystemExit(f"{e['path']}: full row groups are not the leading ones: {[rg['num_rows'] for rg in rgs]}")
        k = full[i % len(full)]
        col = rgs[k]["columns"][COLUMN]
        if col["num_values"] != FULL_RG * ROW_LEN:
            raise SystemExit(f"{e['path']} rg{k}: num_values {col['num_values']}")
        rows.append([
            e["path"], e["size"], e["lfs"]["oid"], fbytes, hashlib.sha256(footer).hexdigest(), meta[3], len(rgs),
            k, rgs[k]["num_rows"], col["chunk_start"], col["compressed"], col["num_values"], col["codec"],
        ])
    head = ["path", "file_size", "lfs_sha256", "footer_bytes", "footer_sha256", "file_rows", "n_row_groups",
            "rg_index", "rg_rows", "chunk_offset", "chunk_bytes", "num_values", "codec"]
    with open(out_path, "w") as fh:
        fh.write("\t".join(head) + "\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    tot_chunk = sum(r[10] for r in rows)
    tot_footer = sum(r[3] for r in rows)
    print(f"files={len(rows)} scans={sum(r[8] for r in rows)} chunk_bytes={tot_chunk} footer_bytes={tot_footer} "
          f"download_bytes={tot_chunk + tot_footer} primary_bytes={sum(r[11] for r in rows) * 4}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: discover_pins.py TREE_JSON TAILS_DIR OUT_TSV")
    main(*sys.argv[1:])
