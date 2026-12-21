#!/usr/bin/env python3
"""Semantic validation of the downloaded more_precip station zips + sha256 inventory.

Usage: validate_zips.py <downloads/<id> dir>

For every zip in plan.tsv: exact size, zip CRCs, exactly one
produkt_nieder_tag_*.txt member, the exact product header
STATIONS_ID;MESS_DATUM;QN_6;RS;RSF;SH_TAG;NSH_TAG;eor (after stripping),
and for every row: 8 fields ending in 'eor', the zip's station id, an 8-digit
MESS_DATUM and an integer SH_TAG. Row-order or value-domain anomalies are
not fatal here; the build excludes such stations and lists them. Writes
download_inventory.tsv (file name, size, sha256, product member, rows, valid
SH_TAG count) because DWD publishes no checksums.
"""
from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_6", "RS", "RSF", "SH_TAG", "NSH_TAG", "eor"]


def main() -> int:
    dl = Path(sys.argv[1])
    zdir = dl / "historical"
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    inv = ["file_name\tsize_bytes\tsha256\tproduct_member\tproduct_rows\tsh_tag_valid"]
    no_sh = 0
    for name, size, *_ in plan:
        p = zdir / name
        sid = int(name.split("_")[2])
        data = p.read_bytes()
        if len(data) != int(size):
            sys.exit(f"{name}: size {len(data)} != {size}")
        sha = hashlib.sha256(data).hexdigest()
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                sys.exit(f"{name}: CRC error in member {bad}")
            prod = [m for m in z.namelist() if m.startswith("produkt_nieder_tag_") and m.endswith(".txt")]
            if len(prod) != 1:
                sys.exit(f"{name}: expected one product member, got {prod}")
            lines = z.read(prod[0]).decode("latin-1").splitlines()
        if len(lines) < 2 or [c.strip() for c in lines[0].split(";")] != HEADER:
            sys.exit(f"{name}: unexpected product header {lines[:1]}")
        valid = 0
        for line in lines[1:]:
            if not line.strip():
                continue
            f = line.split(";")
            if len(f) != 8 or f[7].strip() != "eor" or int(f[0]) != sid:
                sys.exit(f"{name}: row {line!r} malformed or not station {sid}")
            d = f[1].strip()
            if len(d) != 8 or not d.isdigit():
                sys.exit(f"{name}: MESS_DATUM {d!r}")
            if int(f[5]) != -999:
                valid += 1
        if valid == 0:
            no_sh += 1
        inv.append(f"{name}\t{size}\t{sha}\t{prod[0]}\t{len(lines) - 1}\t{valid}")
    (dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n", encoding="utf-8")
    print(f"semantic_validation=ok zips={len(plan)} zips_without_any_sh_tag={no_sh}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
