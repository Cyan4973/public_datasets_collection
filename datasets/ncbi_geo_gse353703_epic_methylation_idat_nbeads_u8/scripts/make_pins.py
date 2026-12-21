#!/usr/bin/env python3
"""Regenerate scripts/pinned_files.tsv from local copies of the GSE353703
series filelist.txt and the GPL33022 (MethylationEPIC v2.0) series matrix.
This documents how the pinned IDATs were resolved.

Selection rule:
  * role=primary: the Grn *.idat.gz of every GSM that the GPL33022 series
    matrix assigns to platform GPL33022 (86 GSMs, ascending accession order).
    The 18 GSMs on GPL21145 (EPIC v1) are excluded: they carry a different
    bead-type manifest (N=1,051,943 vs 1,105,209).
  * role=red_check: the Red *.idat.gz of the first primary GSM, fetched only
    to confirm that the Red IDAT carries the same NBeads vector as the Grn IDAT
    (it is never emitted).

GEO publishes no checksums for supplementary files. With an optional fourth
argument (a directory holding already-downloaded IDAT.gz files), the sha256
column is (re)filled from those local files; otherwise sha256 values already
present in the existing output file are preserved. "-" marks a not-yet-pinned hash.

Usage: make_pins.py <filelist.txt> <GSE353703-GPL33022_series_matrix.txt.gz> <pinned_files.tsv> [<idat_dir>]
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^(GSM\d+)_(\d{12})_(R\d\dC\d\d)_(Grn|Red)\.idat\.gz$")
PLATFORM = "GPL33022"


def main() -> int:
    filelist, matrix, output = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    idat_dir = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    listed: dict[str, int] = {}
    for line in filelist.read_text(encoding="ascii").splitlines():
        parts = line.split("\t")  # the Time column contains a space
        if len(parts) == 5 and parts[0] == "File" and parts[4] == "IDAT":
            listed[parts[1]] = int(parts[3])
    accessions: list[str] = []
    platforms: list[str] = []
    for line in gzip.open(matrix, "rt", encoding="utf-8"):
        parts = next(csv.reader([line.rstrip("\r\n")], delimiter="\t"))
        if parts and parts[0] == "!Sample_geo_accession":
            accessions = parts[1:]
        elif parts and parts[0] == "!Sample_platform_id":
            platforms = parts[1:]
    gsms = sorted((g for g, p in zip(accessions, platforms) if p == PLATFORM), key=lambda g: int(g[3:]))
    if not gsms:
        raise SystemExit("no GPL33022 GSMs in the matrix")
    by_gsm: dict[str, dict[str, tuple[str, int, str, str]]] = {}
    for name, size in listed.items():
        match = NAME_RE.match(name)
        if not match:
            raise SystemExit(f"unexpected IDAT name {name!r}")
        gsm, barcode, position, channel = match.groups()
        by_gsm.setdefault(gsm, {})[channel] = (name, size, barcode, position)
    old_sha: dict[str, str] = {}
    if output.exists():
        for row in csv.DictReader(output.open(encoding="ascii"), delimiter="\t"):
            if row.get("sha256") and row["sha256"] != "-":
                old_sha[row["file_name"]] = row["sha256"]
    rows = []
    for i, gsm in enumerate(gsms):
        chans = by_gsm.get(gsm, {})
        if sorted(chans) != ["Grn", "Red"]:
            raise SystemExit(f"{gsm}: expected one Grn and one Red IDAT, found {sorted(chans)}")
        wanted = [("Grn", "primary")] + ([("Red", "red_check")] if i == 0 else [])
        for channel, role in wanted:
            name, size, barcode, position = chans[channel]
            digest = old_sha.get(name, "")
            if idat_dir and (idat_dir / name).is_file():
                data = (idat_dir / name).read_bytes()
                if len(data) != size:
                    raise SystemExit(f"{name}: local size {len(data)} != listed {size}")
                digest = hashlib.sha256(data).hexdigest()
            rows.append([gsm, name, str(size), barcode, position, channel, role, digest or "-"])
    header = ["gsm", "file_name", "size_bytes", "chip_barcode", "array_position", "channel", "role", "sha256"]
    output.write_text("\n".join("\t".join(r) for r in [header] + rows) + "\n", encoding="ascii")
    prim = [r for r in rows if r[6] == "primary"]
    print(
        f"gsms={len(gsms)} primary_files={len(prim)} primary_bytes={sum(int(r[2]) for r in prim)} "
        f"all_bytes={sum(int(r[2]) for r in rows)} pinned_sha256={sum(1 for r in rows if r[7] != '-')} "
        f"first={gsms[0]} last={gsms[-1]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
