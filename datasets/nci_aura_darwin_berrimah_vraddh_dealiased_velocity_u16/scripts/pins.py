#!/usr/bin/env python3
"""Reader for the pinned volumes.tsv (written by discover.sh)."""
from __future__ import annotations

from pathlib import Path

FIELDS = ("date", "member", "zip_path", "zip_size", "zip_last_modified", "entry_offset",
          "data_rel", "compressed_size", "uncompressed_size", "crc32", "tarlist_file_kb",
          "tarlist_low_refl_area_km2")
INTS = ("zip_size", "entry_offset", "data_rel", "compressed_size", "uncompressed_size",
        "tarlist_file_kb")


def read_volumes(path: Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != len(FIELDS):
            raise SystemExit(f"volumes.tsv: bad row {line!r}")
        row = dict(zip(FIELDS, parts))
        for k in INTS:
            row[k] = int(row[k])
        row["crc32"] = int(row["crc32"], 16)
        row["entry_size"] = row["data_rel"] + row["compressed_size"]
        row["local_name"] = row["member"] + ".zipentry"
        rows.append(row)
    names = [r["member"] for r in rows]
    if len(set(names)) != len(names) or len({r["date"] for r in rows}) != len(rows):
        raise SystemExit("volumes.tsv: duplicate member or day")
    if names != sorted(names):
        raise SystemExit("volumes.tsv: rows are not in chronological order")
    return rows
