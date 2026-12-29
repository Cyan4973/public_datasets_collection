#!/usr/bin/env python3
"""Authoring-time discovery: build files.tsv from the Solr listing and header prefixes.

Usage: discover.py --solr solr.json --headers DIR --out files.tsv
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capabl  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--solr", required=True)
    ap.add_argument("--headers", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    docs = json.load(open(a.solr))["response"]["docs"]
    cdfs = sorted((d for d in docs if d.get("fileName", "").endswith(".cdf")), key=lambda d: d["fileName"])
    rows = []
    for d in cdfs:
        with open(os.path.join(a.headers, d["fileName"] + ".h"), "rb") as f:
            prefix = f.read()
        info = capabl.hbsr_layout(prefix, d["size"])
        if d.get("checksumAlgorithm") != "SHA-1":
            raise SystemExit(f"unexpected checksum algorithm for {d['fileName']}")
        rows.append((d["fileName"], d["id"], d["size"], d["checksum"], info["n_time"], info["begin"], info["nbytes"]))
    with open(a.out, "w") as f:
        f.write("file_name\tobject_id\tfile_size\tfile_sha1\tn_time\thbsr_begin\thbsr_nbytes\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"files={len(rows)} hbsr_bytes={sum(r[6] for r in rows)} values={sum(r[6] for r in rows) // 8}"
          f" n_time={min(r[4] for r in rows)}..{max(r[4] for r in rows)}")


if __name__ == "__main__":
    main()
