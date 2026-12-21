"""Validate the downloaded SPARC 463 CSVs against the pinned inventory.

Checks per file: exact size, Pennsieve composite sha256, and the exact header
line of its pinned layout (or, for the single headerless file, that its first
line is a data row with five fields). Files failing a check are deleted so a
re-run of download.sh refetches them. Writes download_inventory.json on success.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uromoca_common as C  # noqa: E402

TS_RE = re.compile(r"^'\d{2}-[A-Z][a-z]{2}-\d{4} \d{2}:\d{2}:\d{2}'$")


def first_line(path: str) -> str:
    with open(path, "rb") as handle:
        return handle.readline().decode("latin-1").rstrip("\r\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", required=True)
    args = parser.parse_args()
    root = os.path.join(args.download_dir, "primary")
    inventory = C.read_inventory()
    problems = []
    total = 0
    for row in inventory:
        path = os.path.join(root, row["key"])
        if not os.path.isfile(path):
            problems.append(f"missing {row['key']}")
            continue
        size = os.path.getsize(path)
        bad = None
        if size != row["size_bytes"]:
            bad = f"size {size} != {row['size_bytes']}"
        else:
            sha = C.pennsieve_composite_sha256(path)
            if sha != row["composite_sha256"]:
                bad = f"composite sha256 {sha} != {row['composite_sha256']}"
            else:
                head = first_line(path)
                expected = C.LAYOUT_HEADERS[row["layout"]]
                if expected:
                    if head not in expected:
                        bad = f"header {head!r} not in layout {row['layout']}"
                else:
                    fields = head.split(",")
                    if len(fields) != 5 or not TS_RE.match(fields[0]):
                        bad = f"headerless file first line not a 5-field data row: {head!r}"
        if bad:
            problems.append(f"{row['key']}: {bad}")
            os.remove(path)
            continue
        total += size
    if problems:
        for p in problems:
            print("INVALID", p, file=sys.stderr)
        print(f"{len(problems)} invalid/missing files (deleted where present); re-run download.sh", file=sys.stderr)
        return 1
    out = {
        "dataset_id": C.DATASET_ID,
        "file_count": len(inventory),
        "total_bytes": total,
        "files": [
            {"key": r["key"], "size_bytes": r["size_bytes"], "composite_sha256": r["composite_sha256"], "layout": r["layout"]}
            for r in inventory
        ],
    }
    with open(os.path.join(args.download_dir, "download_inventory.json"), "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1)
    print(f"validated {len(inventory)} CSV files, {total} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
