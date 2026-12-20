#!/usr/bin/env python3
"""HydroRIVERS v1.0 regional shapefile -> de-interleaved float64 vertex streams.

Pure standard library. Sub-commands:

  check-zip <zip> <region>   validate a downloaded regional zip (download.sh)
  selftest                   parser self-test on synthetic shapefiles
  build --data-dir D --recipe-dir R

Shapefile layout (ESRI Shapefile Technical Description, 1998):
  100-byte main header: file code 9994 (BE int32 @0), file length in 16-bit
  words (BE int32 @24), version 1000 (LE int32 @28), shape type (LE int32 @32),
  bbox Xmin Ymin Xmax Ymax (LE float64 @36..68).
  Each record: BE int32 record number (1-based, sequential), BE int32 content
  length in 16-bit words, then the content: LE int32 shape type, LE 4 x float64
  record bbox, LE int32 NumParts, LE int32 NumPoints, NumParts x LE int32 part
  start indices, NumPoints x (LE float64 X, LE float64 Y).

Build walks the .shp sequentially through the record headers (the verifier
walks it independently through the .shx offsets). Every record must be a
PolyLine (type 3); null shapes, any other type, NumParts < 1, NumPoints < 1,
bad part indices, empty parts, non-sequential record numbers or a content
length that disagrees with NumParts/NumPoints are fatal. Multi-part records
are concatenated in stored order (the parts' point arrays are contiguous in
the record, so this is simply the stored point order); their count is
reported. X (longitude) and Y (latitude) go to two separate raw little-endian
float64 streams, one file per region per coordinate.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import struct
import sys
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64"
REGIONS = ["af", "ar", "as", "au", "eu", "gr", "na", "sa", "si"]
SERIES = {"x": "reach_vertex_lon_f64", "y": "reach_vertex_lat_f64"}
LATTICE = 480.0            # 1/480 degree = half of a 15 arc-second cell
LATTICE_TOL_DEG = 1e-8     # max distance of any vertex from the k/480 lattice
BBOX_TOL_DEG = 1e-9
MIN_DISTINCT = 1000
MAX_FILL = 0.80
HERE = Path(__file__).resolve().parent


class ShpError(ValueError):
    pass


def load_pins() -> dict:
    return json.loads((HERE / "pins.json").read_text())


def member_name(region: str, ext: str) -> str:
    return f"HydroRIVERS_v10_{region}_shp/HydroRIVERS_v10_{region}.{ext}"


# --------------------------------------------------------------------------
# shapefile parsing (sequential walk)
# --------------------------------------------------------------------------

def parse_header(buf: bytes) -> dict:
    if len(buf) < 100:
        raise ShpError("shp shorter than the 100-byte header")
    file_code, = struct.unpack_from(">i", buf, 0)
    words, = struct.unpack_from(">i", buf, 24)
    version, shape_type = struct.unpack_from("<ii", buf, 28)
    xmin, ymin, xmax, ymax = struct.unpack_from("<4d", buf, 36)
    if file_code != 9994:
        raise ShpError(f"bad file code {file_code}")
    if version != 1000:
        raise ShpError(f"bad version {version}")
    if shape_type != 3:
        raise ShpError(f"file shape type {shape_type} is not 3 (PolyLine)")
    if words * 2 != len(buf):
        raise ShpError(f"header length {words * 2} != buffer length {len(buf)}")
    if not (xmin <= xmax and ymin <= ymax):
        raise ShpError("degenerate header bbox")
    return {"xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax}


def parse_shp(buf: bytes):
    """Return (xs, ys, stats) for a PolyLine shapefile held in memory."""
    hdr = parse_header(buf)
    xs = array("d")
    ys = array("d")
    n = len(buf)
    p = 100
    expect = 1
    multipart = 0
    single_point = 0
    bbox_exact = 0
    unpack_ii = struct.Struct(">ii").unpack_from
    unpack_body = struct.Struct("<i4dii").unpack_from
    while p < n:
        if p + 8 > n:
            raise ShpError(f"truncated record header at {p}")
        rn, words = unpack_ii(buf, p)
        if rn != expect:
            raise ShpError(f"record number {rn} at offset {p}, expected {expect}")
        clen = words * 2
        body = p + 8
        if clen < 4 or body + clen > n:
            raise ShpError(f"record {rn}: bad content length {clen}")
        st, = struct.unpack_from("<i", buf, body)
        if st != 3:
            raise ShpError(f"record {rn}: shape type {st} (null or non-PolyLine shape)")
        if clen < 44:
            raise ShpError(f"record {rn}: content too short for a PolyLine")
        _, rxmin, rymin, rxmax, rymax, nparts, npts = unpack_body(buf, body)
        if nparts < 1:
            raise ShpError(f"record {rn}: NumParts={nparts}")
        if npts < 1:
            raise ShpError(f"record {rn}: NumPoints={npts}")
        if clen != 44 + 4 * nparts + 16 * npts:
            raise ShpError(f"record {rn}: content length {clen} != 44+4*{nparts}+16*{npts}")
        parts = struct.unpack_from(f"<{nparts}i", buf, body + 44)
        if parts[0] != 0:
            raise ShpError(f"record {rn}: first part index {parts[0]}")
        bounds = list(parts) + [npts]
        for a, b in zip(bounds, bounds[1:]):
            if b <= a:
                raise ShpError(f"record {rn}: empty or decreasing part {a}->{b}")
        if nparts > 1:
            multipart += 1
        if npts == 1:
            single_point += 1
        pts = struct.unpack_from(f"<{2 * npts}d", buf, body + 44 + 4 * nparts)
        rx = pts[0::2]
        ry = pts[1::2]
        mnx, mxx, mny, mxy = min(rx), max(rx), min(ry), max(ry)
        if (mnx < rxmin - BBOX_TOL_DEG or mxx > rxmax + BBOX_TOL_DEG
                or mny < rymin - BBOX_TOL_DEG or mxy > rymax + BBOX_TOL_DEG):
            raise ShpError(f"record {rn}: vertex outside its record bbox")
        if (mnx, mny, mxx, mxy) == (rxmin, rymin, rxmax, rymax):
            bbox_exact += 1
        xs.extend(rx)
        ys.extend(ry)
        p = body + clen
        expect += 1
    records = expect - 1
    if records == 0:
        raise ShpError("no records")
    stats = {
        "header_bbox": hdr,
        "record_count": records,
        "vertex_count": len(xs),
        "multipart_record_count": multipart,
        "single_point_record_count": single_point,
        "record_bbox_exact_count": bbox_exact,
    }
    return xs, ys, stats


def lattice_stats(values: array, lo: float, hi: float, label: str) -> dict:
    """Check every value is finite, inside [lo, hi] and within 1e-8 deg of k/480.

    Returns distinct lattice count, largest single-value fill, cell-edge share
    (even k: cell boundaries; odd k: 15-arc-second cell centres) and min/max.
    """
    if len(values) == 0:
        raise ShpError(f"{label}: empty stream")
    tol = LATTICE_TOL_DEG * LATTICE
    kmin = math.floor(lo * LATTICE) - 2
    kmax = math.ceil(hi * LATTICE) + 2
    hist = [0] * (kmax - kmin + 1)
    lo_t = lo - BBOX_TOL_DEG
    hi_t = hi + BBOX_TOL_DEG
    for v in values:
        if not (lo_t <= v <= hi_t):  # also rejects NaN
            raise ShpError(f"{label}: value {v!r} outside header bbox [{lo}, {hi}]")
        r = v * LATTICE
        k = round(r)
        if abs(r - k) > tol:
            raise ShpError(f"{label}: value {v!r} is {abs(r - k) / LATTICE:.3e} deg off the 1/480 lattice")
        hist[k - kmin] += 1
    n = len(values)
    distinct = sum(1 for c in hist if c)
    even = sum(hist[i] for i in range(len(hist)) if (i + kmin) % 2 == 0)
    return {
        "min": min(values),
        "max": max(values),
        "distinct_lattice_values": distinct,
        "max_fill_fraction": max(hist) / n,
        "cell_edge_fraction": even / n,
    }


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array("d", values)
        values.byteswap()
    return values.tobytes()


# --------------------------------------------------------------------------
# zip validation (download.sh)
# --------------------------------------------------------------------------

def check_zip(path: str, region: str) -> None:
    pins = load_pins()["regions"][region]
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        got = [(i.filename, i.compress_type, i.compress_size, i.file_size, f"{i.CRC:08x}") for i in infos]
        want = [(m["name"], m["method"], m["compressed_size"], m["size"], m["crc32"]) for m in pins["members"]]
        if got != want:
            raise ShpError(f"member list mismatch for {region}:\n got  {got}\n want {want}")
        bad = zf.testzip()  # decompresses every member and checks CRC32
        if bad is not None:
            raise ShpError(f"CRC failure in member {bad}")
        prj = zf.read(member_name(region, "prj")).decode("ascii", "replace")
        if "GCS_WGS_1984" not in prj or "D_WGS_1984" not in prj:
            raise ShpError(f"unexpected projection: {prj!r}")
        with zf.open(member_name(region, "shp")) as fh:
            head = fh.read(100)
        size = zf.getinfo(member_name(region, "shp")).file_size
        file_code, = struct.unpack_from(">i", head, 0)
        words, = struct.unpack_from(">i", head, 24)
        version, shape_type = struct.unpack_from("<ii", head, 28)
        if (file_code, version, shape_type, words * 2) != (9994, 1000, 3, size):
            raise ShpError(f"bad shp header code={file_code} version={version} type={shape_type} len={words * 2} size={size}")
        shx_size = zf.getinfo(member_name(region, "shx")).file_size
        with zf.open(member_name(region, "dbf")) as fh:
            dbf_head = fh.read(32)
        dbf_n, = struct.unpack_from("<I", dbf_head, 4)
        if (shx_size - 100) % 8 or (shx_size - 100) // 8 != dbf_n:
            raise ShpError(f"shx/dbf record count mismatch shx={(shx_size - 100) / 8} dbf={dbf_n}")
    print(f"check-zip ok region={region} members={len(infos)} records={dbf_n}")


# --------------------------------------------------------------------------
# self-test
# --------------------------------------------------------------------------

def synth_shp(records, file_type=3, bbox=None, renumber=None, bad_len=False):
    """records: list of (shape_type, parts_list_of_point_lists)."""
    body = bytearray()
    allx, ally = [], []
    for idx, (st, parts) in enumerate(records):
        if st == 0:
            content = struct.pack("<i", 0)
        else:
            pts = [pt for part in parts for pt in part]
            xs = [a for a, _ in pts] or [0.0]
            ys = [b for _, b in pts] or [0.0]
            allx += xs
            ally += ys
            starts, acc = [], 0
            for part in parts:
                starts.append(acc)
                acc += len(part)
            content = struct.pack("<i4dii", st, min(xs), min(ys), max(xs), max(ys), len(parts), len(pts))
            content += struct.pack(f"<{len(starts)}i", *starts)
            content += b"".join(struct.pack("<dd", a, b) for a, b in pts)
        rn = idx + 1 if renumber is None else renumber[idx]
        words = len(content) // 2 + (1 if bad_len and idx == 0 else 0)
        body += struct.pack(">ii", rn, words) + content
    if bbox is None:
        bbox = (min(allx or [0]), min(ally or [0]), max(allx or [0]), max(ally or [0]))
    hdr = struct.pack(">i", 9994) + b"\0" * 20 + struct.pack(">i", (100 + len(body)) // 2)
    hdr += struct.pack("<ii", 1000, file_type) + struct.pack("<4d", *bbox) + b"\0" * 32
    return bytes(hdr + body)


def selftest() -> None:
    c = lambda k: (k + 0.5) / 240.0 - 4.1e-10   # cell centre with GIS low-bit residue
    e = lambda k: k / 240.0 + 1.3e-10            # cell edge
    r1 = [[(c(100), c(-50)), (c(101), c(-50)), (c(101), c(-49))]]
    r2 = [[(c(5), c(7)), (e(6), c(7))], [(c(8), c(9)), (c(9), c(9)), (c(9), e(10))]]   # multi-part
    r3 = [[(e(-3), e(4)), (c(-3), c(4))]]
    buf = synth_shp([(3, r1), (3, r2), (3, r3)])
    xs, ys, st = parse_shp(buf)
    want = [pt for rec in (r1, r2, r3) for part in rec for pt in part]
    assert list(xs) == [a for a, _ in want] and list(ys) == [b for _, b in want], "point order"
    assert st["record_count"] == 3 and st["vertex_count"] == 10 and st["multipart_record_count"] == 1, st
    hb = st["header_bbox"]
    lx = lattice_stats(xs, hb["xmin"], hb["xmax"], "x")
    assert lx["cell_edge_fraction"] == 2 / 10, lx
    raw = to_le_bytes(xs)
    assert struct.unpack(f"<{len(xs)}d", raw) == tuple(xs)

    def must_fail(name, fn):
        try:
            fn()
        except ShpError:
            return
        raise AssertionError(f"selftest: {name} was not rejected")

    must_fail("null shape", lambda: parse_shp(synth_shp([(3, r1), (0, [])])))
    must_fail("zero points", lambda: parse_shp(synth_shp([(3, r1), (3, [[]])])))
    must_fail("polygon record", lambda: parse_shp(synth_shp([(5, r1)])))
    must_fail("file type 5", lambda: parse_shp(synth_shp([(3, r1)], file_type=5)))
    must_fail("record numbering", lambda: parse_shp(synth_shp([(3, r1), (3, r3)], renumber=[1, 3])))
    must_fail("content length", lambda: parse_shp(synth_shp([(3, r1), (3, r3)], bad_len=True)))
    off = [[(c(100) + 3e-6, c(-50)), (c(101), c(-50))]]
    xs2, _, st2 = parse_shp(synth_shp([(3, off)]))
    must_fail("off-lattice", lambda: lattice_stats(xs2, st2["header_bbox"]["xmin"], st2["header_bbox"]["xmax"], "x"))
    xs3, _, _ = parse_shp(synth_shp([(3, r1)]))
    must_fail("outside bbox", lambda: lattice_stats(xs3, c(100), c(100), "x"))
    must_fail("nan", lambda: lattice_stats(array("d", [float("nan")]), 0.0, 1.0, "x"))
    print("selftest ok (parser, multi-part concatenation, lattice/bbox checks, 9 rejection cases)")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def build(data_root: Path, recipe_dir: Path) -> None:
    pins = load_pins()
    dl = data_root / "downloads" / DATASET_ID
    samples = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in [index_dir, filtered] + [samples / s for s in SERIES.values()]:
        d.mkdir(parents=True, exist_ok=True)
    rows = []
    stats_all = {}
    for region in REGIONS:
        zpath = dl / pins["regions"][region]["zip"]
        if not zpath.is_file() or zpath.stat().st_size != pins["regions"][region]["size_bytes"]:
            raise SystemExit(f"missing or wrong-size local zip {zpath}; run download.sh")
        with zipfile.ZipFile(zpath) as zf:
            buf = zf.read(member_name(region, "shp"))      # zipfile checks CRC32
            shx_size = zf.getinfo(member_name(region, "shx")).file_size
        xs, ys, st = parse_shp(buf)
        del buf
        if st["record_count"] != (shx_size - 100) // 8:
            raise ShpError(f"{region}: {st['record_count']} records but shx lists {(shx_size - 100) // 8}")
        hb = st["header_bbox"]
        per = {"x": lattice_stats(xs, hb["xmin"], hb["xmax"], f"{region}.x"),
               "y": lattice_stats(ys, hb["ymin"], hb["ymax"], f"{region}.y")}
        if xs == ys:
            raise ShpError(f"{region}: X and Y streams identical")
        for axis, arr in (("x", xs), ("y", ys)):
            s = per[axis]
            if s["distinct_lattice_values"] < MIN_DISTINCT or s["max_fill_fraction"] >= MAX_FILL or s["min"] == s["max"]:
                raise ShpError(f"{region}.{axis}: degenerate stream {s}")
            sid = SERIES[axis]
            rel = f"samples/{DATASET_ID}/{sid}/hydrorivers_v10_{region}_{'lon' if axis == 'x' else 'lat'}.f64le.bin"
            raw = to_le_bytes(arr)
            out = data_root / rel
            tmp = out.with_suffix(".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, out)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(arr),
                "region": region,
                "source_member": member_name(region, "shp"),
                "source_field": f"PolyLine record Points[].{axis.upper()}",
                "record_count": st["record_count"],
                "multipart_record_count": st["multipart_record_count"],
                "min": s["min"],
                "max": s["max"],
                "distinct_lattice_values": s["distinct_lattice_values"],
                "max_fill_fraction": round(s["max_fill_fraction"], 6),
                "cell_edge_fraction": round(s["cell_edge_fraction"], 6),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        stats_all[region] = {**st, "x": per["x"], "y": per["y"]}
        print(f"region={region} records={st['record_count']} vertices={st['vertex_count']} "
              f"multipart={st['multipart_record_count']} single_point={st['single_point_record_count']} "
              f"x_distinct={per['x']['distinct_lattice_values']} y_distinct={per['y']['distinct_lattice_values']} "
              f"edge_x={per['x']['cell_edge_fraction']:.4f} edge_y={per['y']['cell_edge_fraction']:.4f}", flush=True)
        del xs, ys
    idx = index_dir / "samples.jsonl"
    with open(idx.with_suffix(".tmp"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx.with_suffix(".tmp"), idx)
    (filtered / "ingest_stats.json").write_text(json.dumps(stats_all, indent=1, sort_keys=True))
    for sid in SERIES.values():
        sel = [r for r in rows if r["series_id"] == sid]
        print(f"series={sid} samples={len(sel)} bytes={sum(r['sample_size_bytes'] for r in sel)} "
              f"values={sum(r['value_count'] for r in sel)}")
    print(f"total primary bytes={sum(r['sample_size_bytes'] for r in rows)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
    c.add_argument("zip")
    c.add_argument("region", choices=REGIONS)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    b.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-zip":
            check_zip(a.zip, a.region)
        elif a.cmd == "selftest":
            selftest()
        else:
            build(Path(a.data_dir), Path(a.recipe_dir))
    except (ShpError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
