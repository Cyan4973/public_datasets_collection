#!/usr/bin/env python3
"""List the tar members contained in the downloaded AFM.tar.gz prefix.

usage: list_prefix.py PREFIX_FILE OUT_TSV MIN_COMPLETE_QI

Semantic payload validation for download.sh: the prefix must be a gzip
stream holding a GNU tar whose first JPK map is the pinned
'AFM/cell_height/cell no 8 pro-data-2025.03.17-23.48.31.707.jpk-qi-data'
(248,298,444 bytes), and at least MIN_COMPLETE_QI complete .jpk-qi-data
members. Every member (complete or truncated) is written to OUT_TSV.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tarstream import GzipPrefixReader, iter_members  # noqa: E402

# JPKQI_SELFTEST_* overrides exist only for the offline synthetic self-test.
FIRST_QI_NAME = os.environ.get("JPKQI_SELFTEST_FIRST_NAME", "AFM/cell_height/cell no 8 pro-data-2025.03.17-23.48.31.707.jpk-qi-data")
FIRST_QI_SIZE = int(os.environ.get("JPKQI_SELFTEST_FIRST_SIZE", "248298444"))


def main() -> int:
    prefix, out_tsv, min_complete = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    with prefix.open("rb") as handle:
        if handle.read(3) != b"\x1f\x8b\x08":
            print(f"FATAL: {prefix} is not a gzip/deflate stream", file=sys.stderr)
            return 1
        handle.seek(0)
        reader = GzipPrefixReader(handle)
        rows = []
        for i, m in enumerate(iter_members(reader)):
            rows.append(m)
        complete_qi = [m for m in rows if m.typeflag in ("0", "7") and m.name.endswith(".jpk-qi-data") and not m.truncated]
    tmp = out_tsv.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as out:
        out.write("ordinal\ttypeflag\tname\tsize\ttar_data_offset\tcomplete\n")
        for i, m in enumerate(rows):
            out.write(f"{i}\t{m.typeflag}\t{m.name}\t{m.size}\t{m.data_offset}\t{'no' if m.truncated else 'yes'}\n")
    tmp.replace(out_tsv)
    for i, m in enumerate(rows):
        print(f"member {i} type={m.typeflag} size={m.size} complete={'no' if m.truncated else 'yes'} name={m.name}")
    print(f"members={len(rows)} complete_jpk_qi_data={len(complete_qi)} decompressed_tar_bytes={reader.offset}")
    if not complete_qi or complete_qi[0].name != FIRST_QI_NAME or complete_qi[0].size != FIRST_QI_SIZE:
        print("FATAL: first complete .jpk-qi-data member does not match the pinned name/size", file=sys.stderr)
        return 1
    if len(complete_qi) < min_complete:
        print(f"FATAL: only {len(complete_qi)} complete .jpk-qi-data members (< {min_complete})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
