#!/usr/bin/env python3
"""Resolve the pinned record list (sources.tsv) for the HMI SHARP mask recipe.

Run via discover.sh (author time only; download.sh never re-pins). Steps:
  1. one jsoc_info op=rs_list query (fetched with curl) for hmi.sharp_720s at
     the 62 quarterly epochs 00:00:00 TAI on 1 Jan/Apr/Jul/Oct, 2010-07-01 ..
     2025-10-01, keys HARPNUM, T_REC, NPIX, QUALITY, segments bitmap and
     conf_disambig (SUMS paths and dims);
  2. a paced HEAD request (curl -I -L, never an export request) per segment
     file for its Content-Length;
  3. writes sources.tsv sorted by (T_REC, HARPNUM). Records whose segment path
     is missing, whose dims differ between segments, or whose files do not
     answer 200 are listed on stderr and left out.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse

DS = "hmi.sharp_720s"
SEGS = ("bitmap", "conf_disambig")
JSOC = "http://jsoc.stanford.edu"


def epochs() -> list[str]:
    out = []
    for y in range(2010, 2026):
        for m in (1, 4, 7, 10):
            if (2010, 7) <= (y, m) <= (2025, 10):
                out.append(f"{y}.{m:02d}.01_00:00:00_TAI")
    return out


def jsoc_info_url(eps: list[str]) -> str:
    ds = f"{DS}[][{','.join(eps)}]"
    q = {"ds": ds, "op": "rs_list", "key": "HARPNUM,T_REC,NPIX,QUALITY", "seg": ",".join(SEGS)}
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
    ap.add_argument("--pace", type=float, default=0.15)
    ap.add_argument("--head-cache", help="TSV cache of HEAD results (path, size) so reruns resume")
    a = ap.parse_args()
    cache: dict[str, int] = {}
    if a.head_cache:
        try:
            for line in open(a.head_cache):
                p, s = line.rstrip("\n").split("\t")
                cache[p] = int(s)
        except FileNotFoundError:
            pass
    cache_fh = open(a.head_cache, "a") if a.head_cache else None
    url = jsoc_info_url(epochs())
    raw = subprocess.run(["curl", "-sf", "--max-time", "300", url], capture_output=True, check=True).stdout
    open(a.json_out, "wb").write(raw)
    d = json.loads(raw)
    if d.get("status") != 0:
        raise SystemExit(f"jsoc_info status {d.get('status')}")
    kw = {k["name"]: k["values"] for k in d["keywords"]}
    sg = {s["name"]: s for s in d["segments"]}
    n = len(kw["HARPNUM"])
    rows = []
    for i in range(n):
        t, h = kw["T_REC"][i], int(kw["HARPNUM"][i])
        paths = [sg[s]["values"][i] for s in SEGS]
        dims = [sg[s]["dims"][i] for s in SEGS]
        if not all(p.startswith("/SUM") and p.endswith(f"/{s}.fits") for p, s in zip(paths, SEGS)):
            print(f"skip t_rec={t} harp={h} paths={paths}", file=sys.stderr)
            continue
        if dims[0] != dims[1] or "x" not in dims[0]:
            print(f"skip t_rec={t} harp={h} dims={dims}", file=sys.stderr)
            continue
        sizes = []
        for p in paths:
            if p in cache:
                sizes.append(cache[p])
                continue
            size = head_size(p)
            sizes.append(size)
            if size is not None and cache_fh:
                cache_fh.write(f"{p}\t{size}\n")
                cache_fh.flush()
            time.sleep(a.pace)
        if None in sizes:
            print(f"skip t_rec={t} harp={h} head={sizes}", file=sys.stderr)
            continue
        nx, ny = map(int, dims[0].split("x"))
        rows.append((t, h, nx, ny, sizes[0], sizes[1], kw["QUALITY"][i], kw["NPIX"][i], paths[0].rsplit("/", 1)[0]))
        if len(rows) % 50 == 0:
            print(f"resolved {len(rows)}/{n}", file=sys.stderr)
    rows.sort(key=lambda r: (r[0], r[1]))
    with open(a.out, "w") as f:
        f.write("t_rec\tharpnum\tnx\tny\tbitmap_bytes\tconf_disambig_bytes\tquality\tnpix\tsums_dir_at_discovery\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"records={len(rows)} of {n} epochs={len(set(r[0] for r in rows))} "
          f"pixels={sum(r[2] * r[3] for r in rows)} bytes={sum(r[4] + r[5] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
