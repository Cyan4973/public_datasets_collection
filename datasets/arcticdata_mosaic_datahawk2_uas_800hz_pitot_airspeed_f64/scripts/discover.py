#!/usr/bin/env python3
"""Regenerate flights.tsv from a Solr listing and the 16 KB header prefixes.

Used once at authoring time by discover.sh (not by download/build/verify).
Selection rule: sort the package's *_A1.nc files by file name (the name embeds
the UTC flight start, so this is chronological), then keep the K = 40 files at
indices round(i * (N - 1) / (K - 1)), i = 0..K-1. With N = 87 this is
deterministic and spans the whole campaign (Mar-Jul 2020).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

VAR = "Airspeed_Pitot"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--solr", required=True)
    ap.add_argument("--headers", required=True, help="directory of <fileName>.h prefixes")
    ap.add_argument("--keep", type=int, default=40)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    docs = json.loads(Path(args.solr).read_text())["response"]["docs"]
    a1 = sorted((d for d in docs if d.get("fileName", "").endswith("_A1.nc")), key=lambda d: d["fileName"])
    n = len(a1)
    k = args.keep
    idx = [round(i * (n - 1) / (k - 1)) for i in range(k)]
    if len(set(idx)) != k:
        raise SystemExit("selection indices collide")
    lines = ["file_name\tobject_id\tfile_size\tfile_md5\tpitot_begin\tpitot_nbytes\tvalue_count"]
    total = 0
    for i in idx:
        d = a1[i]
        h = cdf3.parse_header((Path(args.headers) / f"{d['fileName']}.h").read_bytes())
        if h["format"] != "CDF-1":
            raise SystemExit(f"{d['fileName']}: unexpected {h['format']}")
        begin, nbytes, count = cdf3.fixed_variable_span(h, VAR)
        last = h["variables"][h["variable_order"][-1]]
        if last["begin"] + last["vsize"] != int(d["size"]):
            raise SystemExit(f"{d['fileName']}: header does not account for file size")
        lines.append(f"{d['fileName']}\t{d['id']}\t{d['size']}\t{d['checksum']}\t{begin}\t{nbytes}\t{count}")
        total += nbytes
    Path(args.out).write_text("\n".join(lines) + "\n")
    print(f"a1_files={n} kept={k} pitot_bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
