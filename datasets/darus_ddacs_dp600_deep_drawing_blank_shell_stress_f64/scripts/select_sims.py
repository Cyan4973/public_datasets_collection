#!/usr/bin/env python3
"""Deterministic simulation selection for the DDACS blank-stress recipe.

Inputs: the Dataverse dataset JSON, process_parameters.tab (``?format=original``,
a comma-separated file despite the name) and one central-directory TSV per
corner zip (written by ``ddacs_zip.py tail-entries``).

Rule (documented in the manifest and README):

* drop the 396 ``rddac == True`` rows (separate rddac.zip package);
* group the remaining rows into the 6 geometry corners
  (geometry, curvature_radius, bottom_radius, wall_angle);
* sort each corner by index and take PER_CORNER rows at positions
  ``floor((k + 0.5) * n / PER_CORNER)`` for k = 0..PER_CORNER-1.

The index order nests friction (innermost), thickness, material scaling and
blank-holder force, so the even stride spreads every corner's picks over all
three of its zip packages and over the whole parameter product.

Output: selection.tsv with the parameters, the containing zip (DaRUS file id,
name, size, md5) and the member's central-directory metadata.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

PER_CORNER = 16
COLUMNS = ["index", "geometry", "curvature_radius", "bottom_radius", "wall_angle",
           "material_scaling_factor", "sheet_metal_thickness", "friction_coefficient",
           "blankholder_force", "split", "zip_file_id", "zip_name", "zip_size", "zip_md5",
           "member", "crc32", "member_size", "local_header_offset"]


def main() -> int:
    ds_json, pp_path, cd_dir, out_path = sys.argv[1:5]
    files = json.loads(Path(ds_json).read_text(encoding="utf-8"))["data"]["latestVersion"]["files"]
    zips = []
    for f in files:
        df = f["dataFile"]
        name = df["filename"]
        stem = name[:-4]
        if name.endswith(".zip") and "_" in stem and stem.replace("_", "").isdigit():
            lo, hi = map(int, stem.split("_"))
            zips.append((lo, hi, df["id"], name, int(df["filesize"]), df["md5"]))
    rows = [r for r in csv.DictReader(open(pp_path, newline="", encoding="utf-8")) if r["rddac"] == "False"]
    corners = defaultdict(list)
    for r in rows:
        corners[(r["geometry"], r["curvature_radius"], r["bottom_radius"], r["wall_angle"])].append(r)
    if len(corners) != 6:
        raise SystemExit(f"expected 6 geometry corners, found {len(corners)}")
    cds = {}
    out = []
    for key in sorted(corners):
        group = sorted(corners[key], key=lambda r: int(r["index"]))
        n = len(group)
        for k in range(PER_CORNER):
            r = group[(2 * k + 1) * n // (2 * PER_CORNER)]
            idx = int(r["index"])
            owner = [z for z in zips if z[0] <= idx <= z[1]]
            if len(owner) != 1:
                raise SystemExit(f"index {idx} maps to {len(owner)} zips")
            lo, hi, fid, zname, zsize, zmd5 = owner[0]
            if fid not in cds:
                lines = (Path(cd_dir) / f"{fid}.cd.tsv").read_text(encoding="utf-8").splitlines()[1:]
                cds[fid] = {ln.split("\t")[0]: ln.split("\t") for ln in lines}
            member = f"{idx}.h5"
            if member not in cds[fid]:
                raise SystemExit(f"{member} not in central directory of {zname}")
            _n, method, crc, csize, usize, lho = cds[fid][member]
            if method != "0" or csize != usize:
                raise SystemExit(f"{member} is not STORED")
            out.append([r[c] for c in COLUMNS[:10]] + [str(fid), zname, str(zsize), zmd5, member, crc, csize, lho])
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for row in out:
            fh.write("\t".join(row) + "\n")
    total = sum(int(r[16]) for r in out)
    print(f"selected={len(out)} zips={len({r[10] for r in out})} member_bytes={total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
