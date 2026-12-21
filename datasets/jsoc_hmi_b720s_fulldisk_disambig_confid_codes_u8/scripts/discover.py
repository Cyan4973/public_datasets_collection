#!/usr/bin/env python3
"""Resolve the pinned epoch list (sources.tsv) for the hmi.B_720s confid_map recipe.

(Author-time only. It still pins disambig sizes, the disambig_bytes column of sources.tsv,
because the recipe originally also collected disambig; that series was dropped at judge
review and download.sh / build.py ignore the column.)

Run via discover.sh, at author time only. download.sh never re-pins. Steps:
  1. one jsoc_info op=rs_list query (fetched with curl) for hmi.B_720s at
     00:00:00 TAI on days 1..7 of every target month (1 Jan / 1 Jul,
     2016-07 .. 2026-07, 21 target months), keys T_REC, QUALITY and the
     processing-version keywords, segments disambig and confid_map;
  2. per target month, keep the FIRST day whose record has QUALITY 0x00000000,
     exactly the pinned processing regime (REGIME below), both segment paths
     and 4096x4096 dims;
  3. one paced HEAD request (curl -I -L, never an export request) per segment
     file for its Content-Length;
  4. write sources.tsv in target order.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse

DS = "hmi.B_720s"
SEGS = ("disambig", "confid_map")
JSOC = "http://jsoc.stanford.edu"
KEYS = ("T_REC", "QUALITY", "INVCODEV", "CODEVER5", "AMBCODEV", "AMBGMTRY", "AMBNEROD", "DATE")
# One processing regime: the vfisvcombine full-disk inversion (in use from the 2016-05 records on)
# and disambig_v3 rev 1.18, spherical geometry, 1-pixel erosion.
REGIME = {
    "INVCODEV": "vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps",
    "CODEVER5": "$Id: disambig_v3.c,v 1.18 2015/04/23 22:05:51 xudong Exp $",
    "AMBCODEV": "disambig_v3 2013 Dec 06",
    "AMBGMTRY": "2",
    "AMBNEROD": "1",
}
DIMS = "4096x4096"


def targets() -> list[tuple[int, int]]:
    out = []
    for y in range(2016, 2027):
        for m in (1, 7):
            if (2016, 7) <= (y, m) <= (2026, 7):
                out.append((y, m))
    return out


def t_rec(y: int, m: int, d: int) -> str:
    return f"{y}.{m:02d}.{d:02d}_00:00:00_TAI"


def jsoc_info_url(recs: list[str]) -> str:
    q = {"ds": f"{DS}[{','.join(recs)}]", "op": "rs_list", "key": ",".join(KEYS), "seg": ",".join(SEGS)}
    return f"{JSOC}/cgi-bin/ajax/jsoc_info?" + urllib.parse.urlencode(q, safe=":,")


def head_size(path: str) -> int | None:
    r = subprocess.run(
        ["curl", "-sIL", "--max-time", "60", "--retry", "3", "--retry-delay", "5", JSOC + path],
        capture_output=True, text=True)
    status, length = None, None
    for line in r.stdout.splitlines():
        if line.startswith("HTTP/"):
            parts = line.split()
            status = parts[1] if len(parts) > 1 else None
            length = None
        elif line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    return length if status == "200" else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--json-out", required=True)
    ap.add_argument("--pace", type=float, default=0.3)
    a = ap.parse_args()
    tg = targets()
    recs = [t_rec(y, m, d) for (y, m) in tg for d in range(1, 8)]
    raw = subprocess.run(["curl", "-sf", "--max-time", "300", jsoc_info_url(recs)],
                         capture_output=True, check=True).stdout
    open(a.json_out, "wb").write(raw)
    d = json.loads(raw)
    if d.get("status") != 0:
        raise SystemExit(f"jsoc_info status {d.get('status')}")
    kw = {k["name"]: k["values"] for k in d["keywords"]}
    sg = {s["name"]: s for s in d["segments"]}
    by_rec = {}
    for i in range(len(kw["T_REC"])):
        by_rec[kw["T_REC"][i]] = {**{k: kw[k][i] for k in KEYS},
                                  **{f"{s}_path": sg[s]["values"][i] for s in SEGS},
                                  **{f"{s}_dims": sg[s]["dims"][i] for s in SEGS}}
    rows = []
    for (y, m) in tg:
        chosen = None
        for day in range(1, 8):
            r = by_rec.get(t_rec(y, m, day))
            why = []
            if r is None:
                why.append("no record")
            else:
                if r["QUALITY"] != "0x00000000":
                    why.append(f"QUALITY={r['QUALITY']}")
                for k, v in REGIME.items():
                    if str(r[k]) != v:
                        why.append(f"{k}={r[k]!r}")
                for s in SEGS:
                    if not (r[f"{s}_path"].startswith("/SUM") and r[f"{s}_path"].endswith(f"/{s}.fits")):
                        why.append(f"{s}_path={r[f'{s}_path']!r}")
                    if r[f"{s}_dims"] != DIMS:
                        why.append(f"{s}_dims={r[f'{s}_dims']!r}")
            if why:
                print(f"reject {t_rec(y, m, day)}: {'; '.join(why)}", file=sys.stderr)
                continue
            sizes = []
            for s in SEGS:
                sizes.append(head_size(r[f"{s}_path"]))
                time.sleep(a.pace)
            if None in sizes:
                print(f"reject {t_rec(y, m, day)}: HEAD {sizes}", file=sys.stderr)
                continue
            chosen = (r, sizes)
            break
        if chosen is None:
            print(f"target {y}-{m:02d}: no acceptable record on days 1..7", file=sys.stderr)
            continue
        r, sizes = chosen
        sdir = r["disambig_path"].rsplit("/", 1)[0]
        if r["confid_map_path"].rsplit("/", 1)[0] != sdir:
            raise SystemExit(f"segments of {r['T_REC']} live in different SUMS dirs")
        rows.append([f"{y}-{m:02d}", r["T_REC"], r["QUALITY"], r["DATE"], str(sizes[0]), str(sizes[1]), sdir]
                    + [str(r[k]) for k in REGIME])
        print(f"target {y}-{m:02d} -> {r['T_REC']} sizes={sizes}", file=sys.stderr)
    with open(a.out, "w") as f:
        f.write("\t".join(["target_month", "t_rec", "quality", "date_processed", "disambig_bytes", "confid_map_bytes",
                           "sums_dir_at_discovery"] + [k.lower() for k in REGIME]) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(f"epochs={len(rows)} of {len(tg)} bytes={sum(int(r[4]) + int(r[5]) for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
