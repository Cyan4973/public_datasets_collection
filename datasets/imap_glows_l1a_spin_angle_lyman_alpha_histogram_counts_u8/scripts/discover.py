#!/usr/bin/env python3
"""Authoring-time helper: deterministic pointing selection for sources.tsv.

Step ``select``: read the IMAP SDC query result
(``https://api.imap-mission.com/query?instrument=glows&data_level=l1a&descriptor=hist``),
keep released ``.cdf`` files of major version 1 only, take the highest minor
version per repointing (one file per pointing; a pointing never mixes two
versions), keep the science-HV era (repointing >= MIN_REPOINTING = 128,
2026-01-16; earlier pointings ran the channeltron at the commissioning HV
settings 1349 / 1426 with ~3x lower counts), sort by repointing number and
keep every STRIDE-th pointing starting at index OFFSET (content-blind).
Prints ``repointing<TAB>start_date<TAB>file_path<TAB>version``.

Step ``finalize``: join that list with the per-file response headers captured by
discover.sh (one-byte range GET through the /download redirect:
Content-Range total, ETag, Last-Modified) into sources.tsv.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

MIN_REPOINTING = 128
STRIDE = 3
OFFSET = 1
NAME_RE = re.compile(
    r"^imap/glows/l1a/(\d{4})/(\d{2})/imap_glows_l1a_hist_(\d{8})-repoint(\d{5})_v(\d{3})\.(\d{4})\.cdf$")


def select(query_json: str) -> list[tuple[str, str, str, str]]:
    rows = json.load(open(query_json, encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit("query result is not a non-empty JSON list")
    best: dict[int, dict] = {}
    for r in rows:
        if r.get("instrument") != "glows" or r.get("descriptor") != "hist" or r.get("data_level") != "l1a" \
                or r.get("extension") != "cdf":
            continue
        if r.get("released") is not True or int(r["major_version"]) != 1:
            continue
        m = NAME_RE.match(r["file_path"])
        if not m or m.group(3) != r["start_date"] or m.group(1) + m.group(2) != r["start_date"][:6] \
                or int(m.group(4)) != int(r["repointing"]):
            raise SystemExit(f"unexpected file_path {r['file_path']}")
        key = (int(r["major_version"]), int(r["minor_version"]))
        if r["version"] != f"v{key[0]:03d}.{key[1]:04d}" or m.group(5) + "." + m.group(6) != r["version"][1:]:
            raise SystemExit(f"version mismatch {r}")
        rp = int(r["repointing"])
        cur = best.get(rp)
        if cur is not None and cur["start_date"] != r["start_date"]:
            raise SystemExit(f"repointing {rp} listed under two start dates")
        if cur is None or key > (int(cur["major_version"]), int(cur["minor_version"])):
            best[rp] = r
    allp = sorted(best)
    pointings = [rp for rp in allp if rp >= MIN_REPOINTING]
    print(f"{len(rows)} query rows, {len(allp)} pointings {allp[0]}..{allp[-1]}; "
          f"{len(pointings)} science-HV pointings {pointings[0]}..{pointings[-1]}", file=sys.stderr)
    return [(f"{rp:05d}", best[rp]["start_date"], best[rp]["file_path"], best[rp]["version"])
            for i, rp in enumerate(pointings) if i % STRIDE == OFFSET]


def finalize(selected: str, headers: str, out: str) -> None:
    hdr = {}
    for line in open(headers, encoding="utf-8"):
        rp, size, etag, lm = line.rstrip("\n").split("\t")
        hdr[rp] = (size, etag, lm)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("repointing\tstart_date\tversion\tfile_path\tsize_bytes\ts3_etag\tlast_modified\n")
        n = 0
        for line in open(selected, encoding="utf-8"):
            rp, day, path, version = line.rstrip("\n").split("\t")
            size, etag, lm = hdr[rp]
            if not re.fullmatch(r"[0-9a-f]{32}", etag) or not size.isdigit() or int(size) < 200_000:
                raise SystemExit(f"{rp}: bad header facts {hdr[rp]}")
            fh.write(f"{rp}\t{day}\t{version}\t{path}\t{size}\t{etag}\t{lm}\n")
            n += 1
    print(f"wrote {n} rows to {out}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("query_json")
    f = sub.add_parser("finalize")
    f.add_argument("selected")
    f.add_argument("headers")
    f.add_argument("out")
    a = ap.parse_args()
    if a.cmd == "select":
        for row in select(a.query_json):
            print("\t".join(row))
    else:
        finalize(a.selected, a.headers, a.out)


if __name__ == "__main__":
    main()
