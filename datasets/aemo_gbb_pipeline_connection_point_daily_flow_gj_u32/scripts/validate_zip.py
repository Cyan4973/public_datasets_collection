"""Semantic validation of one downloaded GBB bulk zip (called by download.sh).

usage: validate_zip.py <zip_path> <member> <kind: 2018_2023|2023_2028> <provenance_json_out> <url>

Checks: single CSV member with a valid CRC (zipfile reads the whole member),
exact header, every row structurally valid (gbb_common.iter_rows: ids, dates,
FlowDirection, Quality in OK/NIL, OK quantities exactly 3 decimals, >= 0,
fit uint32 GJ), a plausible row count, and gas-date coverage of the span the
recipe relies on (the 2023_2028 file must reach the pinned cutoff).
Writes a provenance JSON (size, sha256, row/date stats) on success.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gbb_common import GAS_DATE_CUTOFF, GBBError, iter_rows  # noqa: E402

RULES = {
    # kind: (min_rows, latest allowed first gas date, earliest allowed last gas date)
    "2018_2023": (500_000, "2018/10/01", "2023/09/01"),
    "2023_2028": (400_000, "2023/10/31", GAS_DATE_CUTOFF),
}


def main() -> int:
    zip_path, member, kind, prov_out, url = sys.argv[1:6]
    min_rows, first_max, last_min = RULES[kind]
    rows = ok = nil = 0
    dmin = dmax = None
    keys = set()
    vmax = 0
    try:
        for gd, cpid, direction, quality, gj, _lu, _fid, _n, _s in iter_rows(zip_path, member):
            rows += 1
            if quality == "OK":
                ok += 1
                vmax = max(vmax, gj)
            else:
                nil += 1
            if dmin is None or gd < dmin:
                dmin = gd
            if dmax is None or gd > dmax:
                dmax = gd
            keys.add((cpid, direction))
    except (GBBError, OSError, EOFError, Exception) as exc:  # zipfile.BadZipFile, CRC errors, csv errors
        print(f"INVALID {zip_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    problems = []
    if rows < min_rows:
        problems.append(f"only {rows} rows (< {min_rows})")
    if dmin is None or dmin > first_max:
        problems.append(f"first gas date {dmin} later than {first_max}")
    if dmax is None or dmax < last_min:
        problems.append(f"last gas date {dmax} earlier than {last_min}")
    if ok < 0.95 * rows:
        problems.append(f"OK rows {ok}/{rows} below 95%")
    if problems:
        print(f"INVALID {zip_path}: " + "; ".join(problems), file=sys.stderr)
        return 1
    h = hashlib.sha256()
    with open(zip_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    prov = {
        "url": url,
        "member": member,
        "size_bytes": os.path.getsize(zip_path),
        "sha256": h.hexdigest(),
        "validated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rows": rows,
        "ok_rows": ok,
        "nil_rows": nil,
        "first_gas_date": dmin,
        "last_gas_date": dmax,
        "point_direction_keys": len(keys),
        "max_ok_gj": vmax,
    }
    with open(prov_out, "w") as fh:
        json.dump(prov, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(f"valid {os.path.basename(zip_path)} rows={rows} ok={ok} nil={nil} dates={dmin}..{dmax} "
          f"keys={len(keys)} max_gj={vmax} sha256={prov['sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
