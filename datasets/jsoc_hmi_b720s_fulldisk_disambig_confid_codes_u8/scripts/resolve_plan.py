#!/usr/bin/env python3
"""Turn sources.tsv + a fresh jsoc_info rs_list response into the download plan.

usage: resolve_plan.py SOURCES_TSV JSOC_INFO_JSON|- PLAN_OUT
For each pinned record (T_REC) the current SUMS path of the confid_map segment
(the only segment collected; disambig was dropped at judge review) is taken
from the jsoc_info response (SUMS directories move when JSOC re-stages storage
units). The response must still show the pinned QUALITY, processing DATE and
version keywords (INVCODEV, CODEVER5, AMBCODEV, AMBGMTRY, AMBNEROD) and
4096x4096 dims; any change means JSOC reprocessed the record and the recipe
must be re-pinned with discover.sh (fatal). If the response is unavailable
("-") or lacks the record, the directory recorded at discovery time is used.
Writes: filename, url_path, size_bytes, segment, t_rec, path_source.
"""

from __future__ import annotations

import csv
import json
import re
import sys

SEGS = ("confid_map",)
PATH_RE = re.compile(r"^(/SUM\d+(/D\d+)+/S\d{5})/(disambig|confid_map)\.fits$")
DIR_RE = re.compile(r"^/SUM\d+(/D\d+)+/S\d{5}$")
PINNED_KEYS = {"QUALITY": "quality", "DATE": "date_processed", "INVCODEV": "invcodev", "CODEVER5": "codever5",
               "AMBCODEV": "ambcodev", "AMBGMTRY": "ambgmtry", "AMBNEROD": "ambnerod"}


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
        for i in range(len(kw["T_REC"])):
            current[kw["T_REC"][i]] = (
                {k: str(kw[k][i]) for k in PINNED_KEYS},
                {s: (sg[s]["values"][i], sg[s]["dims"][i]) for s in SEGS},
            )
    rows = list(csv.DictReader(open(src_path, newline=""), delimiter="\t"))
    n_current = n_fallback = 0
    with open(out_path, "w") as out:
        for r in rows:
            t = r["t_rec"]
            cur = current.get(t)
            if cur is not None:
                keys, segs = cur
                changed = {k: (keys[k], r[col]) for k, col in PINNED_KEYS.items() if keys[k] != r[col]}
                if changed:
                    raise SystemExit(f"record {t} changed upstream {changed}; re-pin with discover.sh")
            for s in SEGS:
                path, source = None, "jsoc_info"
                if cur is not None:
                    p, dm = cur[1][s]
                    if dm != "4096x4096":
                        raise SystemExit(f"dims changed upstream for {t} {s}: {dm}")
                    m = PATH_RE.match(p)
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
                name = f"{date_tag(t)}_{s}.fits"
                out.write("\t".join([name, path, r[f"{s}_bytes"], s, t, source]) + "\n")
    print(f"plan files={len(SEGS) * len(rows)} from_jsoc_info={n_current} from_pinned_dir={n_fallback}")


if __name__ == "__main__":
    main()
