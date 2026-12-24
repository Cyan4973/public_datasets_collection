#!/usr/bin/env python3
"""Semantic payload checks called by download.sh.

  check_payload.py evidence <aareadme.txt>
  check_payload.py file <img_path> <sources.tsv> <product_id>   -> prints full-file SHA-256
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctx  # noqa: E402


def main():
    mode = sys.argv[1]
    if mode == "evidence":
        text = open(sys.argv[2], "rb").read().decode("latin-1")
        for need in ("MRO CONTEXT CAMERA (CTX) EXPERIMENT DATA RECORD (EDR) ARCHIVE",
                     "National Aeronautics and", "Malin Space Science Systems"):
            if need not in text:
                sys.exit(f"evidence: AAREADME lacks {need!r}")
        if re.search(r"(?i)copyright|proprietary|all rights reserved|licen[cs]e", text):
            sys.exit("evidence: AAREADME now carries copyright/license/proprietary text; review rights")
        print("evidence_ok")
    elif mode == "file":
        path, sources, pid = sys.argv[2], sys.argv[3], sys.argv[4]
        rows = [r for r in ctx.read_sources(sources) if r["product_id"] == pid]
        if len(rows) != 1:
            sys.exit(f"{pid}: not exactly one sources.tsv row")
        try:
            _, _, sha = ctx.file_check(path, rows[0])
        except ValueError as e:
            sys.exit(f"{pid}: {e}")
        print(sha)
    else:
        sys.exit("unknown mode")


if __name__ == "__main__":
    main()
