#!/usr/bin/env python3
"""Independent verifier for hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64.

Does not import the builder. For every region it re-reads the local zip,
walks the .shp through the .shx index (offset/length pairs) instead of the
record-header chain the builder follows, cross-checks the .dbf record count,
gathers every record's point block into one buffer and de-interleaves it with
array slicing, then requires the re-derived X and Y byte streams to equal the
sample files byte-for-byte (and their sha256 to match the index). It also
re-checks the lattice (k/480 deg within 1e-8 deg), the header bbox, finiteness
and degeneracy, the index schema, and the manifest's sample_count and
total_size_bytes per series.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64"
REGIONS = ["af", "ar", "as", "au", "eu", "gr", "na", "sa", "si"]
SERIES = {"x": "reach_vertex_lon_f64", "y": "reach_vertex_lat_f64"}
STEP = 1.0 / 480.0
TOL = 1e-8
BBOX_TOL = 1e-9
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


class VerifyError(Exception):
    pass


def derive(shp: bytes, shx: bytes, dbf_n: int):
    if struct.unpack_from(">i", shp, 0)[0] != 9994 or struct.unpack_from(">i", shx, 0)[0] != 9994:
        raise VerifyError("bad file code")
    if struct.unpack_from(">i", shp, 24)[0] * 2 != len(shp) or struct.unpack_from(">i", shx, 24)[0] * 2 != len(shx):
        raise VerifyError("header file length disagrees with member size")
    if struct.unpack_from("<i", shp, 32)[0] != 3 or struct.unpack_from("<i", shx, 32)[0] != 3:
        raise VerifyError("shape type is not PolyLine")
    if shp[36:68] != shx[36:68]:
        raise VerifyError("shp and shx header bboxes differ")
    bbox = struct.unpack_from("<4d", shp, 36)
    n = (len(shx) - 100) // 8
    if (len(shx) - 100) % 8 or n != dbf_n:
        raise VerifyError(f"shx lists {n} records, dbf {dbf_n}")
    index = struct.unpack_from(f">{2 * n}i", shx, 100)
    pts = bytearray()
    pos = 100
    multipart = 0
    for i in range(n):
        off = index[2 * i] * 2
        clen = index[2 * i + 1] * 2
        if off != pos:
            raise VerifyError(f"record {i + 1}: shx offset {off} leaves a gap/overlap (expected {pos})")
        rn, words = struct.unpack_from(">ii", shp, off)
        if rn != i + 1 or words * 2 != clen:
            raise VerifyError(f"record {i + 1}: header ({rn}, {words * 2}) disagrees with shx")
        st, nparts, npts = struct.unpack_from("<i32xii", shp, off + 8)
        if st != 3 or nparts < 1 or npts < 1:
            raise VerifyError(f"record {i + 1}: type={st} parts={nparts} points={npts}")
        if clen != 44 + 4 * nparts + 16 * npts:
            raise VerifyError(f"record {i + 1}: content length mismatch")
        starts = struct.unpack_from(f"<{nparts}i", shp, off + 52)
        bounds = starts + (npts,)
        if starts[0] != 0 or any(b <= a for a, b in zip(bounds, bounds[1:])):
            raise VerifyError(f"record {i + 1}: bad part starts {starts}")
        multipart += nparts > 1
        p0 = off + 52 + 4 * nparts
        pts += shp[p0:p0 + 16 * npts]
        pos = off + 8 + clen
    if pos != len(shp):
        raise VerifyError(f"{len(shp) - pos} trailing bytes after the last indexed record")
    a = array("d")
    a.frombytes(bytes(pts))
    if sys.byteorder != "little":
        a.byteswap()
    xs, ys = a[0::2], a[1::2]
    return xs, ys, bbox, n, multipart


def check_axis(vals: array, lo: float, hi: float, label: str):
    if not vals:
        raise VerifyError(f"{label}: empty")
    counts = {}
    for v in vals:
        if not math.isfinite(v) or v < lo - BBOX_TOL or v > hi + BBOX_TOL:
            raise VerifyError(f"{label}: {v!r} not finite or outside [{lo}, {hi}]")
        k = math.floor(v / STEP + 0.5)
        if abs(v - k * STEP) > TOL:
            raise VerifyError(f"{label}: {v!r} off the 1/480 lattice")
        counts[k] = counts.get(k, 0) + 1
    fill = max(counts.values()) / len(vals)
    if len(counts) < 1000 or fill >= 0.80:
        raise VerifyError(f"{label}: degenerate (distinct={len(counts)}, fill={fill:.3f})")
    return len(counts), fill


def selftest():
    def rec(rn, parts):
        pts = [p for part in parts for p in part]
        starts, acc = [], 0
        for part in parts:
            starts.append(acc)
            acc += len(part)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        c = struct.pack("<i4dii", 3, min(xs), min(ys), max(xs), max(ys), len(parts), len(pts))
        c += struct.pack(f"<{len(parts)}i", *starts) + b"".join(struct.pack("<dd", *p) for p in pts)
        return struct.pack(">ii", rn, len(c) // 2) + c

    def files(recs, bbox):
        body = b"".join(recs)
        hdr = lambda L: struct.pack(">i", 9994) + b"\0" * 20 + struct.pack(">i", L // 2) + struct.pack("<ii", 1000, 3) + struct.pack("<4d", *bbox) + b"\0" * 32
        shp = hdr(100 + len(body)) + body
        ix, pos = b"", 100
        for r in recs:
            ix += struct.pack(">ii", pos // 2, (len(r) - 8) // 2)
            pos += len(r)
        return shp, hdr(100 + len(ix)) + ix

    g = lambda k: k * STEP + 2e-10
    r1 = [[(g(1), g(3)), (g(3), g(5))]]
    r2 = [[(g(7), g(9))], [(g(11), g(13)), (g(15), g(17))]]
    shp, shx = files([rec(1, r1), rec(2, r2)], (g(1), g(3), g(15), g(17)))
    xs, ys, bbox, n, mp = derive(shp, shx, 2)
    assert list(xs) == [g(1), g(3), g(7), g(11), g(15)] and list(ys) == [g(3), g(5), g(9), g(13), g(17)] and mp == 1
    for name, args in [("dbf count", (shp, shx, 3)), ("truncated shx", (shp, shx[:-8] , 2))]:
        try:
            derive(*args)
        except (VerifyError, struct.error):
            continue
        raise AssertionError(f"verify selftest: {name} not rejected")
    bad = bytearray(shp)
    struct.pack_into("<i", bad, 108, 0)  # first record -> null shape
    try:
        derive(bytes(bad), shx, 2)
        raise AssertionError("null shape not rejected")
    except VerifyError:
        pass
    try:
        check_axis(array("d", [g(1) + 5e-7]), 0.0, 1.0, "t")
        raise AssertionError("off-lattice not rejected")
    except VerifyError:
        pass
    print("verify selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    selftest()
    pins = json.loads((recipe / "scripts" / "pins.json").read_text())
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                raise VerifyError(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r["float_format"]) != \
                (DATASET_ID, "float", 64, "little", 8, "ieee754"):
            raise VerifyError(f"bad index typing {r}")
        if r["sample_size_bytes"] != 8 * r["value_count"]:
            raise VerifyError(f"size/value mismatch {r['sample_path']}")
        by_path[r["sample_path"]] = r
    if len(rows) != len(REGIONS) * len(SERIES) or len(by_path) != len(rows):
        raise VerifyError(f"expected {len(REGIONS) * len(SERIES)} distinct index rows, got {len(rows)}")
    for region in REGIONS:
        z = root / "downloads" / DATASET_ID / pins["regions"][region]["zip"]
        base = f"HydroRIVERS_v10_{region}_shp/HydroRIVERS_v10_{region}"
        with zipfile.ZipFile(z) as zf:
            shp = zf.read(base + ".shp")
            shx = zf.read(base + ".shx")
            with zf.open(base + ".dbf") as fh:
                dbf_n = struct.unpack_from("<I", fh.read(32), 4)[0]
        xs, ys, bbox, n, mp = derive(shp, shx, dbf_n)
        del shp, shx
        if xs == ys:
            raise VerifyError(f"{region}: X == Y")
        for axis, vals, lo, hi in (("x", xs, bbox[0], bbox[2]), ("y", ys, bbox[1], bbox[3])):
            distinct, fill = check_axis(vals, lo, hi, f"{region}.{axis}")
            rel = f"samples/{DATASET_ID}/{SERIES[axis]}/hydrorivers_v10_{region}_{'lon' if axis == 'x' else 'lat'}.f64le.bin"
            row = by_path.get(rel)
            if row is None or row["series_id"] != SERIES[axis]:
                raise VerifyError(f"no index row for {rel}")
            le = array("d", vals)
            if sys.byteorder != "little":
                le.byteswap()
            want = le.tobytes()
            got = (root / rel).read_bytes()
            if got != want:
                raise VerifyError(f"{rel}: sample bytes differ from the re-derived stream")
            if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(got):
                raise VerifyError(f"{rel}: index counts wrong")
            if row.get("sha256") != hashlib.sha256(got).hexdigest():
                raise VerifyError(f"{rel}: sha256 mismatch")
            if row.get("record_count") != n or row.get("multipart_record_count") != mp:
                raise VerifyError(f"{rel}: record counts wrong")
            if row.get("min") != min(vals) or row.get("max") != max(vals):
                raise VerifyError(f"{rel}: min/max wrong")
            if row.get("distinct_lattice_values") != distinct:
                raise VerifyError(f"{rel}: distinct count wrong")
            print(f"ok {rel} values={len(vals)} records={n} multipart={mp} distinct={distinct} fill={fill:.5f}", flush=True)
    for s in manifest["series"]:
        if s.get("role") != "primary":
            continue
        sel = [r for r in rows if r["series_id"] == s["id"]]
        tot = sum(r["sample_size_bytes"] for r in sel)
        if len(sel) != s["sample_count"] or tot != s["total_size_bytes"]:
            raise VerifyError(f"manifest {s['id']}: declares {s['sample_count']}/{s['total_size_bytes']}, realized {len(sel)}/{tot}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > 1_000_000_000:
        raise VerifyError(f"primary output {total} exceeds 1 GB")
    print(f"verify ok samples={len(rows)} primary_bytes={total}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
