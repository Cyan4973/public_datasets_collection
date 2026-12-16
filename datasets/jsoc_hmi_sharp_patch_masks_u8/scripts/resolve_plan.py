#!/usr/bin/env python3
"""Turn sources.tsv + a fresh jsoc_info rs_list response into the download plan.

usage: resolve_plan.py SOURCES_TSV JSOC_INFO_JSON|- PLAN_OUT
For each pinned (T_REC, HARPNUM) record and segment, the current SUMS path is
taken from the jsoc_info response (SUMS directories move when JSOC re-stages
storage units); if the response is unavailable ("-") or lacks the record, the
directory recorded at discovery time is used. Pinned dims must match the
response dims. Writes: filename, url_path, size_bytes, segment, nx, ny, path_source.
"""

from __future__ import annotations

import csv
import json
import re
import sys

SEGS = ("conf_disambig",)  # bitmap dropped (undocumented codes 17/18/32)
PATH_RE = re.compile(r"^(/SUM\d+(/D\d+)+/S\d{5})/(bitmap|conf_disambig)\.fits$")
DIR_RE = re.compile(r"^/SUM\d+(/D\d+)+/S\d{5}$")


def date_tag(t_rec: str) -> str:
    return t_rec[:10].replace(".", "")


def main() -> None:
    src_path, info_path, out_path = sys.argv[1:4]
    current = {}
    if info_path != "-":
        d = json.load(open(info_path))
        if d.get("status") != 0:
            raise SystemExit(f"jsoc_info status {d.get('status')}")
        kw = {k["name"]: k["values"] for k in d["keywords"]}
        sg = {s["name"]: s for s in d["segments"]}
        for i in range(len(kw["HARPNUM"])):
            key = (kw["T_REC"][i], int(kw["HARPNUM"][i]))
            current[key] = {s: (sg[s]["values"][i], sg[s]["dims"][i]) for s in SEGS}
    rows = list(csv.DictReader(open(src_path, newline=""), delimiter="\t"))
    n_current = n_fallback = 0
    with open(out_path, "w") as out:
        for r in rows:
            key = (r["t_rec"], int(r["harpnum"]))
            dims = f"{r['nx']}x{r['ny']}"
            for s in SEGS:
                path, source = None, "jsoc_info"
                if key in current:
                    p, dm = current[key][s]
                    m = PATH_RE.match(p)
                    if dm != dims:
                        raise SystemExit(f"dims changed upstream for {key} {s}: {dm} != pinned {dims}")
                    if m and m.group(3) == s:
                        path = p
                if path is None:
                    d0 = r["sums_dir_at_discovery"]
                    if not DIR_RE.match(d0):
                        raise SystemExit(f"malformed pinned SUMS dir {d0!r}")
                    path, source = f"{d0}/{s}.fits", "pinned_dir"
                    n_fallback += 1
                else:
                    n_current += 1
                name = f"{date_tag(r['t_rec'])}_harp{int(r['harpnum']):05d}_{s}.fits"
                out.write("\t".join([name, path, r[f"{s}_bytes"], s, r["nx"], r["ny"], source]) + "\n")
    print(f"plan files={len(SEGS) * len(rows)} from_jsoc_info={n_current} from_pinned_dir={n_fallback}")


if __name__ == "__main__":
    main()
