#!/usr/bin/env python3
"""Resolve the pinned epoch list (sources.tsv) for the hmi.ME_720s_fd10 src_continuum recipe.

Run via discover.sh, at author time only. download.sh never re-pins. Steps:
  1. one jsoc_info op=rs_list query (fetched with curl) for hmi.ME_720s_fd10 at
     00:00:00 TAI on days 1..7 of every target month (every 9th month from
     2017-01 to 2026-10, 14 target months), keys T_REC, QUALITY, processing DATE,
     the processing-version keywords INVCODEV / CODEVER4, CALVER64, INVNPRCS and
     the disk geometry (CRPIX1/2, CDELT1, RSUN_OBS, CROTA2), segment src_continuum;
  2. per target month, keep the FIRST day whose record has QUALITY 0x00000000,
     exactly the pinned processing regime (REGIME below: the 'vfisvcombine' VFISV
     build used for every record from 2016-05 on), a src_continuum path and
     4096x4096 dims;
  3. one paced HEAD request (curl -I -L) for the Content-Length and one paced
     5,760-byte range GET for the two FITS header blocks (DATASUM, CHECKSUM,
     ZBITPIX, BLANK, BSCALE, BZERO) per file; never an export request;
  4. write sources.tsv in target order.

Earlier records (2010-04 .. 2016-04) were produced by two older VFISV builds
('vfisv FD10 2012 Jun. 23' and 'vfisv FD10 2013 Apr. 30', vfisv.c 1.24/1.25/1.33)
and are excluded by construction, so the series has one processing regime.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse

DS = "hmi.ME_720s_fd10"
SEG = "src_continuum"
JSOC = "http://jsoc.stanford.edu"
KEYS = ("T_REC", "QUALITY", "DATE", "INVCODEV", "CODEVER4", "CALVER64", "INVNPRCS")
GEOM = ("CRPIX1", "CRPIX2", "CDELT1", "RSUN_OBS", "CROTA2")
REGIME = {
    "INVCODEV": "vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps",
    "CODEVER4": "$Id: vfisv.c,v 1.36 2017/10/20 16:36:12 yliu Exp $",
}
DIMS = "4096x4096"
FIRST, STRIDE, COUNT = (2017, 1), 9, 14


def targets() -> list[tuple[int, int]]:
    out = []
    k = FIRST[0] * 12 + FIRST[1] - 1
    for _ in range(COUNT):
        out.append((k // 12, k % 12 + 1))
        k += STRIDE
    return out


def t_rec(y: int, m: int, d: int) -> str:
    return f"{y}.{m:02d}.{d:02d}_00:00:00_TAI"


def jsoc_info_url(recs: list[str]) -> str:
    q = {"ds": f"{DS}[{','.join(recs)}]", "op": "rs_list", "key": ",".join(KEYS + GEOM), "seg": SEG}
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


def header_cards(path: str) -> dict:
    raw = subprocess.run(
        ["curl", "-sfL", "--max-time", "60", "--retry", "3", "--retry-delay", "5", "--range", "0-5759", JSOC + path],
        capture_output=True, check=True).stdout
    if len(raw) != 5760:
        raise SystemExit(f"{path}: header range returned {len(raw)} bytes")
    cards = {}
    for i in range(2880, 5760, 80):
        c = raw[i:i + 80].decode("ascii")
        if c.startswith("END "):
            break
        if c[8:10] == "= ":
            v = c[10:].split("/", 1)[0].strip().strip("'").strip()
            cards.setdefault(c[:8].rstrip(), v)
    for k, want in (("ZBITPIX", "32"), ("ZCMPTYPE", "RICE_1"), ("BLANK", "-2147483648"), ("ZTILE2", "1"),
                    ("ZVAL2", "4"), ("BSCALE", "0.1"), ("BZERO", "0.")):
        if cards.get(k) != want:
            raise SystemExit(f"{path}: {k}={cards.get(k)!r} (want {want})")
    return cards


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
    sg = {s["name"]: s for s in d["segments"]}[SEG]
    by_rec = {}
    for i in range(len(kw["T_REC"])):
        by_rec[kw["T_REC"][i]] = {**{k: kw[k][i] for k in KEYS + GEOM}, "path": sg["values"][i], "dims": sg["dims"][i]}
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
                if not (r["path"].startswith("/SUM") and r["path"].endswith(f"/{SEG}.fits")):
                    why.append(f"path={r['path']!r}")
                if r["dims"] != DIMS:
                    why.append(f"dims={r['dims']!r}")
                for k in GEOM + ("INVNPRCS",):
                    try:
                        float(r[k])
                    except (TypeError, ValueError):
                        why.append(f"{k}={r[k]!r}")
            if why:
                print(f"reject {t_rec(y, m, day)}: {'; '.join(why)}", file=sys.stderr)
                continue
            size = head_size(r["path"])
            time.sleep(a.pace)
            if size is None:
                print(f"reject {t_rec(y, m, day)}: HEAD failed", file=sys.stderr)
                continue
            cards = header_cards(r["path"])
            time.sleep(a.pace)
            chosen = (r, size, cards)
            break
        if chosen is None:
            print(f"target {y}-{m:02d}: no acceptable record on days 1..7", file=sys.stderr)
            continue
        r, size, cards = chosen
        rows.append([f"{y}-{m:02d}", r["T_REC"], r["QUALITY"], r["DATE"], str(size), cards["DATASUM"],
                     cards["CHECKSUM"], r["path"].rsplit("/", 1)[0]] + [str(r[k]) for k in REGIME]
                    + [str(r["CALVER64"]), str(r["INVNPRCS"])] + [str(r[k]) for k in GEOM])
        print(f"target {y}-{m:02d} -> {r['T_REC']} size={size} datasum={cards['DATASUM']}", file=sys.stderr)
    with open(a.out, "w") as f:
        f.write("\t".join(["target_month", "t_rec", "quality", "date_processed", "src_continuum_bytes", "datasum",
                           "checksum", "sums_dir_at_discovery"] + [k.lower() for k in REGIME]
                          + ["calver64", "invnprcs"] + [k.lower() for k in GEOM]) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(f"epochs={len(rows)} of {len(tg)} bytes={sum(int(r[4]) for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
