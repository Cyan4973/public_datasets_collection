#!/usr/bin/env python3
"""Authoring-time helper: deterministic day selection for sources.tsv.

Step ``select``: read the IMAP SDC query result
(``https://api.imap-mission.com/query?instrument=swe&data_level=l1a&descriptor=sci``),
keep released ``.cdf`` files of major version 1 only, take the highest minor
version per UTC day (several days are listed under two minor versions, e.g.
v001.0003 and v001.0004; one file per day is kept), sort by day and keep every
STRIDE-th day (STRIDE = 6: 62 of 369 days, ~60 as the screener asked)
starting at index OFFSET (content-blind; OFFSET = 1 skips the
partial instrument turn-on day 20251021 at index 0, which holds ~10 h of data
with 420 non-nominal-CEM records).
Prints ``start_date<TAB>file_path<TAB>version``.

Step ``finalize``: join that list with the per-file response headers captured by
discover.sh (one-byte range GET through the /download redirect:
Content-Range total, ETag, Last-Modified) into sources.tsv.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

STRIDE = 6
OFFSET = 1
NAME_RE = re.compile(r"^imap/swe/l1a/(\d{4})/(\d{2})/imap_swe_l1a_sci_(\d{8})_v(\d{3})\.(\d{4})\.cdf$")


def select(query_json: str) -> list[tuple[str, str, str]]:
    rows = json.load(open(query_json, encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit("query result is not a non-empty JSON list")
    best: dict[str, dict] = {}
    for r in rows:
        if r.get("instrument") != "swe" or r.get("descriptor") != "sci" or r.get("data_level") != "l1a" \
                or r.get("extension") != "cdf":
            continue
        if r.get("released") is not True or int(r["major_version"]) != 1:
            continue
        m = NAME_RE.match(r["file_path"])
        if not m or m.group(3) != r["start_date"] or m.group(1) + m.group(2) != r["start_date"][:6]:
            raise SystemExit(f"unexpected file_path {r['file_path']}")
        key = (int(r["major_version"]), int(r["minor_version"]))
        if r["version"] != f"v{key[0]:03d}.{key[1]:04d}" or m.group(4) + "." + m.group(5) != r["version"][1:]:
            raise SystemExit(f"version mismatch {r}")
        cur = best.get(r["start_date"])
        if cur is None or key > (int(cur["major_version"]), int(cur["minor_version"])):
            best[r["start_date"]] = r
    days = sorted(best)
    print(f"{len(rows)} query rows, {len(days)} days {days[0]}..{days[-1]}", file=sys.stderr)
    return [(d, best[d]["file_path"], best[d]["version"]) for i, d in enumerate(days) if i % STRIDE == OFFSET]


def finalize(selected: str, headers: str, out: str) -> None:
    hdr = {}
    for line in open(headers, encoding="utf-8"):
        day, size, etag, lm = line.rstrip("\n").split("\t")
        hdr[day] = (size, etag, lm)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("start_date\tversion\tfile_path\tsize_bytes\ts3_etag\tlast_modified\n")
        n = 0
        for line in open(selected, encoding="utf-8"):
            day, path, version = line.rstrip("\n").split("\t")
            size, etag, lm = hdr[day]
            if not re.fullmatch(r"[0-9a-f]{32}", etag) or not size.isdigit() or int(size) < 100_000:
                raise SystemExit(f"{day}: bad header facts {hdr[day]}")
            fh.write(f"{day}\t{version}\t{path}\t{size}\t{etag}\t{lm}\n")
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
