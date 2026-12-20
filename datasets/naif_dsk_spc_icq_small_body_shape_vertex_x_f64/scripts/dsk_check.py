"""Shared validation of one pinned NAIF DSK type-2 SPC ICQ file.

Usage (download.sh):
  dsk_check.py header SOURCES FILE_NAME PATH   -> structural/identity check
  dsk_check.py files SOURCES                   -> list "name<TAB>url<TAB>size<TAB>sha256"

The build imports full_check() for the complete validation.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import das_dsk  # noqa: E402

DLA_VERSION = 1_000_000
LATTICE = 1e-5          # km
MIN_ULP5_RATE = 0.9999  # fraction of values within 2 ulp of a 5-decimal number
MIN_EXACT5_RATE = 0.90  # fraction exactly equal to the nearest double of a 5-decimal number
MAX_F32_RATE = 0.01     # float32-widened files would be ~100 % float32-exact


def load_sources(path):
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t", restval=""))
    names = [r["file_name"] for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate file names in sources.tsv")
    return rows


def source_row(rows, name):
    for r in rows:
        if r["file_name"] == name:
            return r
    raise SystemExit(f"{name} not pinned in sources.tsv")


def header_check(row, path):
    """Identity and structure checks that do not need the bulk arrays."""
    size = Path(path).stat().st_size
    if size != int(row["size_bytes"]):
        raise das_dsk.DasError(f"size {size} != pinned {row['size_bytes']}")
    src = das_dsk.FileSource(path)
    das, version, seg = das_dsk.open_single_dsk02(src)
    q = int(row["q"])
    problems = []
    if das.format != row["binary_format"]:
        problems.append(f"format {das.format} != {row['binary_format']}")
    if das.last_record > size // das_dsk.RECLEN:
        problems.append("directory clusters extend beyond end of file")
    if version != DLA_VERSION:
        problems.append(f"DLA version {version}")
    expect = {
        "center_id": int(row["center_id"]),
        "surface_id": int(row["surface_id"]),
        "frame_code": int(row["frame_code"]),
        "data_class": int(row["data_class"]),
    }
    for key, want in expect.items():
        if getattr(seg, key) != want:
            problems.append(f"{key} {getattr(seg, key)} != {want}")
    if seg.nv != 6 * (q + 1) ** 2:
        problems.append(f"NV {seg.nv} != 6*(Q+1)^2 for Q={q}")
    if seg.np != 12 * q * q:
        problems.append(f"NP {seg.np} != 12*Q^2 for Q={q}")
    b = seg.vtxbds
    if not (b[0] < b[1] and b[2] < b[3] and b[4] < b[5]):
        problems.append(f"degenerate vertex bounds {b}")
    if problems:
        raise das_dsk.DasError("; ".join(problems))
    return src, das, seg


def lattice_stats(values):
    """Return (#within 2 ulp of a 5-decimal value, #exactly 5-decimal, #float32-exact)."""
    near = exact = f32 = 0
    pack, unpack = struct.pack, struct.unpack
    ulp = math.ulp
    for x in values:
        n = round(x * 100000.0)
        d = n / 100000.0
        if d == x:
            exact += 1
            near += 1
        elif abs(d - x) <= 2.0 * ulp(x):
            near += 1
        if unpack("<f", pack("<f", x))[0] == x:
            f32 += 1
    return near, exact, f32


def full_check(row, path):
    """Full validation; returns (seg, vertices array, stats dict)."""
    src, das, seg = header_check(row, path)
    try:
        verts = seg.vertices()
        plates = seg.plates()
    finally:
        src.close()
    nv = seg.nv
    if len(verts) != 3 * nv or len(plates) != 3 * seg.np:
        raise das_dsk.DasError("bulk array length mismatch")
    if min(plates) < 1 or max(plates) > nv:
        raise das_dsk.DasError(f"plate vertex ids outside 1..{nv}: {min(plates)}..{max(plates)}")
    stats = {"nv": nv, "np": seg.np, "vtxbds": seg.vtxbds}
    axes = {}
    for k, name in enumerate("xyz"):
        col = verts[k::3]
        try:
            # round() raises on NaN/inf, so this also rejects non-finite values.
            near, exact, f32 = lattice_stats(col)
        except (ValueError, OverflowError) as exc:
            raise das_dsk.DasError(f"non-finite {name} values") from exc
        lo, hi = min(col), max(col)
        if lo != seg.vtxbds[2 * k] or hi != seg.vtxbds[2 * k + 1]:
            raise das_dsk.DasError(f"{name} min/max {lo}/{hi} != VTXBDS {seg.vtxbds[2*k:2*k+2]}")
        axes[name] = {
            "min": lo, "max": hi,
            "lattice5_within_2ulp_rate": near / nv,
            "lattice5_exact_rate": exact / nv,
            "float32_exact_rate": f32 / nv,
        }
        if near / nv < MIN_ULP5_RATE:
            raise das_dsk.DasError(f"{name}: only {near / nv:.6f} of values on the 1e-5 km lattice")
        if exact / nv < MIN_EXACT5_RATE:
            raise das_dsk.DasError(f"{name}: only {exact / nv:.6f} exactly 5-decimal")
        if f32 / nv > MAX_F32_RATE:
            raise das_dsk.DasError(f"{name}: {f32 / nv:.4f} float32-exact (float32-widened source?)")
    stats["axes"] = axes
    return seg, verts, stats


def main(argv):
    if len(argv) >= 2 and argv[0] == "files":
        for r in load_sources(argv[1]):
            print(f"{r['file_name']}\t{r['url']}\t{r['size_bytes']}\t{r['sha256'].strip() or '-'}")
        return 0
    if len(argv) == 4 and argv[0] == "header":
        row = source_row(load_sources(argv[1]), argv[2])
        try:
            src, das, seg = header_check(row, argv[3])
        except das_dsk.DasError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        src.close()
        print(f"valid {argv[2]} format={das.format} NV={seg.nv} NP={seg.np} "
              f"center={seg.center_id} surface={seg.surface_id} vtxbds={seg.vtxbds}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
