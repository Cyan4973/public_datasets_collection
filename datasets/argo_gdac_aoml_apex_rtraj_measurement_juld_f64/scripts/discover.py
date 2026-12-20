#!/usr/bin/env python3
"""Resolve the pinned download plan for argo_gdac_aoml_apex_rtraj_measurement_juld_f64.

Steps (documented provenance of download_plan.tsv; NOT run by download.sh):
1. Read a locally saved copy of the GDAC trajectory index
   (https://data-argo.ifremer.fr/ar_index_global_traj.txt, rewritten daily) and
   keep rows with file == aoml/<wmo>/<wmo>_Rtraj.nc and profiler_type == 846
   (Teledyne Webb APEX) whose GDAC date_update predates 2026-01-01 (files not
   rewritten during the 2026 AOML reprocessing waves, i.e. stable objects).
2. For each kept row, fetch only the first 24 KiB with one HTTP range request
   (one retry with 256 KiB when the header or fixed variables extend further).
   This covers the classic netCDF header plus the leading fixed variables, and
   the Content-Range header yields the exact object size.
3. Keep files that are classic netCDF CDF-1/CDF-2, FORMAT_VERSION 3.1/3.2,
   PLATFORM_TYPE APEX, WMO_INST_TYPE 846, POSITIONING_SYSTEM ARGOS, DATA_CENTRE
   AO, JULD NC_DOUBLE with units 'days since 1950-01-01 00:00:00 UTC' and
   _FillValue 999999.0, and numrecs >= 1000 (a file with fewer measurement
   records cannot reach the 1,000-value median floor).
4. Write download_plan.tsv in index order with the pinned size and the
   in-file DATE_UPDATE stamp, both re-checked by download.sh.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc3  # noqa: E402

GDAC = "https://data-argo.ifremer.fr/dac/"
PREFIX = 24576
LONG_PREFIX = 262144
UNITS = "days since 1950-01-01 00:00:00 UTC"
DATE_CUTOFF = "20260101000000"
MIN_RECORDS = 1000


def fetch_prefix(url: str, prefix: int = PREFIX) -> tuple[bytes, int]:
    cmd = ["curl", "-sS", "-fL", "--http1.1", "--retry", "4", "--retry-delay", "3", "--max-time", "120",
           "-r", f"0-{prefix - 1}", "-D", "-", "-o", "-", url]
    for attempt in range(5):
        res = subprocess.run(cmd, capture_output=True, check=False)
        if res.returncode == 0:
            break
        time.sleep(5 * (attempt + 1))
    if res.returncode:
        raise RuntimeError(f"{url}: curl rc={res.returncode} {res.stderr.decode(errors='replace')}")
    out = res.stdout
    # split headers (possibly several blocks: proxy + server) from body
    body_start = 0
    total = None
    while True:
        m = re.match(rb"HTTP/[0-9.]+ \d+[^\r\n]*\r?\n(.*?)\r?\n\r?\n", out[body_start:], re.S)
        if not m:
            break
        block = m.group(0)
        cr = re.search(rb"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", block)
        if cr:
            total = int(cr.group(1))
        body_start += len(block)
    if total is None:
        raise RuntimeError(f"{url}: no Content-Range total")
    return out[body_start:], total


def text(data: bytes, var: dict) -> str:
    return data[var["begin"]:var["begin"] + var["inner_bytes"]].decode("latin-1").rstrip("\x00 ")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True, help="local copy of ar_index_global_traj.txt")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sleep", type=float, default=0.05)
    args = ap.parse_args()
    snapshot = ""
    rows = []
    for line in Path(args.index).read_text(encoding="ascii").splitlines():
        if line.startswith("# Date of update"):
            snapshot = line.split(":", 1)[1].strip()
        if not line or line.startswith("#") or line.startswith("file,"):
            continue
        f = line.split(",")
        if (f[0].startswith("aoml/") and f[0].endswith("_Rtraj.nc") and f[5] == "846"
                and f[7] < DATE_CUTOFF):
            rows.append(f)
    print(f"index snapshot={snapshot} aoml_846_rtraj_pre2026={len(rows)}", flush=True)
    kept = []
    stats: dict[str, int] = {}
    for i, f in enumerate(rows):
        url = GDAC + f[0]
        data, size = fetch_prefix(url)
        reason = "kept"
        need = ("FORMAT_VERSION", "PLATFORM_TYPE", "WMO_INST_TYPE", "POSITIONING_SYSTEM",
                "DATA_CENTRE", "DATE_UPDATE", "JULD")
        try:
            try:
                h = nc3.parse_header(data, size)
                short = any(n in h["vars"] and h["vars"][n]["begin"] + h["vars"][n]["inner_bytes"] > len(data)
                            for n in need[:-1])
            except nc3.NcError as exc:
                if "truncated" not in str(exc):
                    raise
                short = True
            if short and size > len(data):
                # longer header (more parameters): one retry with a 256 KiB prefix
                data, size = fetch_prefix(url, LONG_PREFIX)
                h = nc3.parse_header(data, size)
            v = h["vars"]
            if any(n not in v for n in need):
                reason = "missing_vars"
            elif max(v[n]["begin"] + v[n]["inner_bytes"] for n in need[:-1]) > len(data):
                reason = "prefix_too_short"
            else:
                fv = text(data, v["FORMAT_VERSION"])
                ps = text(data, v["POSITIONING_SYSTEM"])
                pt = text(data, v["PLATFORM_TYPE"])
                wit = text(data, v["WMO_INST_TYPE"])
                dc = text(data, v["DATA_CENTRE"])
                du = text(data, v["DATE_UPDATE"])
                j = v["JULD"]
                if fv not in ("3.1", "3.2"):
                    reason = f"format_{fv}"
                elif ps != "ARGOS":
                    reason = f"positioning_{ps}"
                elif pt != "APEX" or wit != "846" or dc != "AO":
                    reason = "platform_mismatch"
                elif (j["type"] != nc3.NC_DOUBLE or not j["is_record"]
                      or j["attrs"].get("units") != UNITS
                      or j["attrs"].get("_FillValue") != [999999.0]):
                    reason = "juld_schema"
                elif h["numrecs"] < MIN_RECORDS:
                    reason = "too_few_records"
                else:
                    kept.append((f[0], f[0].split("/")[1], f[7], du, size, h["numrecs"], fv))
        except (nc3.NcError, UnicodeDecodeError) as exc:
            reason = f"parse_error"
            print(f"parse_error {f[0]}: {exc}", flush=True)
        stats[reason] = stats.get(reason, 0) + 1
        if (i + 1) % 100 == 0:
            print(f"probed={i + 1} kept={len(kept)} stats={stats}", flush=True)
        time.sleep(args.sleep)
    with open(args.out, "w", encoding="ascii") as out:
        out.write("path\twmo\tindex_date_update\tfile_date_update\tsize_bytes\tnumrecs\tformat_version\n")
        for row in kept:
            out.write("\t".join(str(x) for x in row) + "\n")
    print(f"done snapshot={snapshot} kept={len(kept)} bytes={sum(r[4] for r in kept)} stats={stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
