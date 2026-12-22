#!/usr/bin/env python3
"""Selection rule for the PIONIER PICNIC-era FOWLER/SMALL fringe-scan exposures.

Stage 'candidates' (input: ESO TAP dbo.raw CSV):
  rows with instrument PIONIER, dp_cat SCIENCE, dp_type FRINGE,OBJECT, exp_start < 2014-11-01
  (all PICNIC-detector era; the query does this), det_ndit = 100, filter_path 'H,FREE'
  (drops the 40 ND_0.6-attenuated files) and access_estsize 28,000..40,000 (kB): a cheap
  pre-filter for the 51,200 x 658-byte FOWLER-4 SMALL table (33.7 MB decompressed, which
  LZW barely compresses: ~32-34 MB .Z). NSAMPPIX=1, 1024-read scans, LARGE/FREE prisms and
  DOUBLE-readout image cubes have other sizes; the header probe enforces the real regime.
  Groups = (night, object), night = exp_start - 12 h (Paranal local night). Within a night,
  objects are ranked by their first exposure. Ranks 0 and 1 of every night are candidates;
  each candidate lists its files in dp_id (time) order.
  Output TSV: night rank object n_files dp_ids(comma-separated)

Stage 'final' (input: the probe TSV written by discover.sh):
  every probed group that has a passing file contributes that file (the first passing one
  in time order). Keep all rank-0 groups (one per night); then add rank-1 groups, evenly
  spaced in time, until TARGET exposures. Output: the probe rows kept, in dp_id order.
"""
from __future__ import annotations

import csv
import datetime as dt
import sys
from collections import OrderedDict

TARGET = 72
TAP_FIRST = "PIONI.2013-08-21T05:35:19.969"
TAP_ROWS = 22169


def night_of(exp_start: str) -> str:
    t = dt.datetime.fromisoformat(exp_start[:19])
    return (t - dt.timedelta(hours=12)).date().isoformat()


def candidates(path: str) -> None:
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != TAP_ROWS or rows[0]["dp_id"] != TAP_FIRST:
        raise SystemExit(f"unexpected TAP result: {len(rows)} rows, first {rows[0]['dp_id'] if rows else None}")
    rows.sort(key=lambda r: r["dp_id"])
    groups: "OrderedDict[tuple[str, str], list[str]]" = OrderedDict()
    for r in rows:
        if r["det_ndit"] != "100" or r["filter_path"] != "H,FREE":
            continue
        if not 28000 <= int(r["access_estsize"] or 0) <= 40000:
            continue
        groups.setdefault((night_of(r["exp_start"]), r["object"]), []).append(r["dp_id"])
    rank: dict[str, int] = {}
    for (night, obj), dps in groups.items():
        k = rank.get(night, 0)
        rank[night] = k + 1
        if k < 2:
            print("\t".join((night, str(k), obj, str(len(dps)), ",".join(dps))))


def final(path: str) -> None:
    with open(path, newline="", encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle, delimiter="\t") if r["status"] == "ok"]
    rank0 = [r for r in rows if r["rank"] == "0"]
    rank1 = [r for r in rows if r["rank"] == "1"]
    room = max(0, TARGET - len(rank0))
    if room >= len(rank1):
        extra = rank1
    else:
        extra = [rank1[int(i * len(rank1) / room)] for i in range(room)] if room else []
    keep = sorted(rank0 + extra, key=lambda r: r["dp_id"])
    fields = list(rows[0].keys()) if rows else []
    out = csv.DictWriter(sys.stdout, fieldnames=fields, delimiter="\t", lineterminator="\n")
    out.writeheader()
    for r in keep:
        # empty cells (e.g. an empty note) become "-" so no line ends in a tab
        out.writerow({k: (v if v != "" else "-") for k, v in r.items()})
    print(f"final: {len(rank0)} rank-0 + {len(extra)} of {len(rank1)} rank-1 groups = {len(keep)}", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "candidates":
        candidates(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "final":
        final(sys.argv[2])
    else:
        raise SystemExit("usage: discover_select.py candidates TAP.csv | final PROBE.tsv")
