#!/usr/bin/env python3
"""Resolve products.tsv: one Saturn-orbit ELS product per calendar month.

Dev-time tool run by ../discover.sh (NOT by download/build). Network I/O is
done with the curl CLI (subprocess), never urllib.

Selection rule (deterministic):
  1. From the pinned volume INDEX/INDEX.TAB keep rows whose
     FILE_SPECIFICATION_NAME matches /DATA/SATURN/<yyyy>/<range>/<yyyyddd>/
     ELS_<yyyydddhh>_U<n>.LBL (CRUISE, JUPITER and EARTH directories excluded).
  2. For every calendar month that has products, define a target time:
     day 15 of the month at hour 6 * (month_index % 4) (month_index counts
     months from 2004-05), so the 00/06/12/18 h slots rotate.
  3. Rank that month's products by |product start - target| (ties: product
     id) and take the first one that passes:
       - label checks (40-byte FIXED_LENGTH, ROWS == FILE_RECORDS, BINARY,
         ^TABLE/^STRUCTURE names, MD5 present),
       - FILE_RECORDS >= 50,000 (skips short / low-rate fragments),
       - the first 40,000 bytes (1,000 rows) have COLLAPSE_FLAG == 3 for
         >= 95 % of rows and no all-fill DATA rows dominate (< 5 %),
       - Content-Length of the .DAT == FILE_RECORDS * 40,
       - liveness: five 1,000-row range probes spread evenly over the file;
         over their kept rows (flag 3, no fill) the share of rows whose 8
         anodes are all 0 is < 50 % (rejects idle-instrument products such
         as ELS_200501606_U1, all zeros at a fixed energy step).
     At most 12 candidates are tried per month.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import els_common as ec  # noqa: E402

UA = "openzl-public-datasets/1.0 (numeric dataset collection)"


def curl(args: list[str]) -> bytes:
    r = subprocess.run(["curl", "-fsSL", "--retry", "5", "--retry-delay", "3", "--max-time", "120", "-A", UA] + args,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"curl failed {args[-1]}: {r.stderr.decode(errors='replace')[:200]}")
    return r.stdout


def parse_index(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="ascii") as fh:
        fh.readline()
        for ln in fh:
            p = [x.strip().strip('"').strip() for x in ln.rstrip("\r\n").split(",")]
            spec = p[1]
            parts = spec.split("/")
            if len(parts) != 7 or parts[1] != "DATA" or parts[2] != "SATURN":
                continue
            name = parts[6]
            if not (name.startswith("ELS_") and name.endswith(".LBL")):
                continue
            pid = name[:-4]
            stamp = pid.split("_")[1]
            year, doy, hour = int(stamp[:4]), int(stamp[4:7]), int(stamp[7:9])
            start = dt.datetime(year, 1, 1) + dt.timedelta(days=doy - 1, hours=hour)
            rows.append({"product_id": pid, "dir": "/".join(parts[:6]), "start": start, "index_dataset": p[0]})
    return rows


def first_rows_ok(buf: bytes) -> tuple[bool, str]:
    n = len(buf) // 40
    if n < 1000:
        return False, f"short range {len(buf)}"
    f3 = fill = 0
    for i in range(n):
        r = buf[i * 40:(i + 1) * 40]
        if r[13] == 3:
            f3 += 1
        if struct.unpack(">8H", r[24:40]) == (65535,) * 8:
            fill += 1
    if f3 / n < ec.MIN_FLAG3_SHARE:
        return False, f"flag3 share {f3 / n:.3f}"
    if fill / n >= 0.05:
        return False, f"fill rows {fill / n:.3f}"
    return True, "ok"


def liveness_ok(url: str, nrows: int) -> tuple[bool, str]:
    kept = zero = 0
    for k in range(5):
        off = ((nrows - 1000) * k // 4) * 40
        buf = curl(["-r", f"{off}-{off + 39999}", url])
        for i in range(len(buf) // 40):
            r = buf[i * 40:(i + 1) * 40]
            d = struct.unpack(">8H", r[24:40])
            if r[13] != 3 or 65535 in d:
                continue
            kept += 1
            if max(d) == 0:
                zero += 1
    if kept == 0 or zero / kept >= ec.MAX_ZERO_ROW_SHARE:
        return False, f"idle: zero rows {zero}/{kept} in 5 probes"
    return True, "ok"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    prods = parse_index(a.index)
    print(f"saturn ELS products in index: {len(prods)}", flush=True)
    by_month: dict[tuple[int, int], list[dict]] = {}
    for p in prods:
        by_month.setdefault((p["start"].year, p["start"].month), []).append(p)
    out_rows = []
    for (y, m) in sorted(by_month):
        midx = (y - 2004) * 12 + (m - 5)
        target = dt.datetime(y, m, 15, 6 * (midx % 4))
        cands = sorted(by_month[(y, m)], key=lambda p: (abs((p["start"] - target).total_seconds()), p["product_id"]))
        chosen = None
        for p in cands[:12]:
            pid = p["product_id"]
            base = ec.VOLUME_URL + p["dir"] + "/" + pid
            try:
                lab = ec.parse_label(curl([base + ".LBL"]).decode("ascii", errors="replace"))
                ec.check_label(lab, pid)
            except Exception as e:  # noqa: BLE001
                print(f"  skip {pid}: label {e}", flush=True)
                continue
            if lab["file_records"] < ec.MIN_ROWS:
                print(f"  skip {pid}: rows {lab['file_records']}", flush=True)
                continue
            head = curl(["-I", base + ".DAT"]).decode("ascii", errors="replace")
            clen = [ln.split(":", 1)[1].strip() for ln in head.splitlines() if ln.lower().startswith("content-length:")]
            size = lab["file_records"] * 40
            if not clen or int(clen[-1]) != size:
                print(f"  skip {pid}: content-length {clen} != {size}", flush=True)
                continue
            ok, why = first_rows_ok(curl(["-r", "0-39999", base + ".DAT"]))
            if not ok:
                print(f"  skip {pid}: {why}", flush=True)
                continue
            ok, why = liveness_ok(base + ".DAT", lab["file_records"])
            if not ok:
                print(f"  skip {pid}: {why}", flush=True)
                continue
            chosen = (p, lab, size)
            break
        if chosen is None:
            print(f"{y}-{m:02d}: no eligible product", flush=True)
            continue
        p, lab, size = chosen
        out_rows.append([f"{y}-{m:02d}", p["product_id"], p["dir"], str(lab["file_records"]), str(size), lab["md5"],
                         lab["start_time"] or "", lab["target"] or ""])
        print(f"{y}-{m:02d}: {p['product_id']} rows={lab['file_records']} size={size}", flush=True)
    with open(a.out, "w", encoding="ascii") as fh:
        fh.write("month\tproduct_id\tdir\trows\tsize_bytes\tmd5\tstart_time\ttarget\n")
        for r in out_rows:
            fh.write("\t".join(r) + "\n")
    print(f"wrote {len(out_rows)} products, {sum(int(r[4]) for r in out_rows)} bytes", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
