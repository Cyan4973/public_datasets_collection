#!/usr/bin/env python3
"""Assemble whole digitized serial sections of the White et al. 1986 N2U series.

Source: BossDB Neuroglancer precomputed layer white1986/n2u/em, native scale
1_1_50 (uint8, 1 channel, encoding "raw", chunk 2048x2048x1, canvas
12830 x 8346 x 303). Each chunk object is stored gzip-compressed; the raw
payload is the Fortran-order array (x, y, z=1, c=1): byte index x + w*y inside
a chunk of width w = x1 - x0 and height h = y1 - y0 taken from its key (edge
chunks are 542 px wide at x0 = 12288 and 154 px tall at y0 = 8192).

The digitized micrograph sits inside an alignment canvas filled with exact 0.
The value 0 never occurs inside the micrograph area of a probed section (its
grey levels start at 21), so each section is cropped to the tight bounding
box of its non-zero pixels; rotated-edge corners inside that box stay 0.

Subcommands (pure standard library):
  selftest  synthetic canvas with edge chunks -> assembler / crop round trip
  validate  every pinned chunk gunzips to exactly w*h bytes (download.sh)
  build     write one cropped uint8 section per selected z
  verify    independent re-derivation and checks (verify.sh)
"""
import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import zlib

DATASET_ID = "bossdb_white1986_n2u_celegans_archival_tem_sections_u8"
SERIES_ID = "n2u_tem_section_grey_u8"
NX, NY, C = 12830, 8346, 2048
SECTIONS = [1 + round(i * 180 / 13) for i in range(14)]
FILL_MAX = 0.80      # a section with one value at >= 80% of its pixels is degenerate
MIN_DISTINCT = 64
MAX_TOTAL = 1_000_000_000
NONZERO = re.compile(rb"[^\x00]")


class Geom:
    def __init__(self, nx, ny, c):
        self.nx, self.ny, self.c = nx, ny, c
        self.grid = [(x, y) for y in range(0, ny, c) for x in range(0, nx, c)]

    def check_key(self, key):
        (x0, x1), (y0, y1), (z0, z1) = [tuple(map(int, p.split("-"))) for p in key.split("_")]
        if x0 % self.c or y0 % self.c or x1 != min(x0 + self.c, self.nx) or y1 != min(y0 + self.c, self.ny) or z1 != z0 + 1:
            raise SystemExit(f"FATAL: unexpected chunk geometry {key}")
        return x0, x1, y0, y1, z0


G = Geom(NX, NY, C)


def read_table(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("key\t") or line.startswith("#"):
                continue
            key, size, md5 = line.split("\t")
            rows.append((key, int(size), md5))
    return rows


def table_sections(table, geom=G):
    """Group pinned keys by z; each section must hold the complete chunk grid."""
    by_z = collections.defaultdict(dict)
    for key, _size, _md5 in table:
        x0, x1, y0, y1, z0 = geom.check_key(key)
        by_z[z0][(x0, y0)] = key
    for z, grid in by_z.items():
        if set(grid) != set(geom.grid):
            raise SystemExit(f"FATAL: incomplete chunk grid for z={z}")
    return dict(sorted(by_z.items()))


def decoded_size(key, geom=G):
    x0, x1, y0, y1, _ = geom.check_key(key)
    return (x1 - x0) * (y1 - y0)


def chunk_file(chunk_dir, key):
    """<key>.gz (stored gzip, MD5-pinned) or, as a fallback, <key>.raw (decoded payload)."""
    gz = os.path.join(chunk_dir, key + ".gz")
    raw = os.path.join(chunk_dir, key + ".raw")
    has_gz, has_raw = os.path.exists(gz), os.path.exists(raw)
    if has_gz == has_raw:
        raise SystemExit(f"FATAL: chunk {key}: expected exactly one of .gz/.raw (gz={has_gz}, raw={has_raw})")
    return gz if has_gz else raw


def load_chunk(path, expect_bytes):
    raw = open(path, "rb").read()
    if path.endswith(".raw"):
        data = raw
    else:
        if raw[:2] != b"\x1f\x8b":
            raise SystemExit(f"FATAL: {path} is not a stored gzip object")
        data = gzip.decompress(raw)
    if len(data) != expect_bytes:
        raise SystemExit(f"FATAL: {path} decodes to {len(data)} bytes, expected {expect_bytes}")
    return data


def assemble(get_chunk, grid, geom=G):
    """Place every chunk of one section into a zero canvas (y outer, x inner)."""
    nx = geom.nx
    can = bytearray(nx * geom.ny)
    for (_x, _y), key in sorted(grid.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        x0, x1, y0, y1, _ = geom.check_key(key)
        w = x1 - x0
        data = get_chunk(key)
        for y in range(y1 - y0):
            d = (y0 + y) * nx + x0
            can[d:d + w] = data[y * w:(y + 1) * w]
    return can


def bbox(can, nx, ny):
    """Tight bounding box (x0, x1, y0, y1) of non-zero pixels, half-open."""
    xs, xe, ys = nx, 0, []
    for y in range(ny):
        row = can[y * nx:(y + 1) * nx]
        st = len(row) - len(row.lstrip(b"\x00"))
        if st == nx:
            continue
        ys.append(y)
        xs = min(xs, st)
        xe = max(xe, len(row.rstrip(b"\x00")))
    if not ys:
        raise SystemExit("FATAL: section is entirely zero")
    return xs, xe, ys[0], ys[-1] + 1


def crop(can, nx, box):
    x0, x1, y0, y1 = box
    return b"".join(bytes(can[y * nx + x0:y * nx + x1]) for y in range(y0, y1))


def value_stats(buf):
    counts = [buf.count(v) for v in range(256)]
    n = len(buf)
    present = [v for v in range(256) if counts[v]]
    top = max(range(256), key=lambda v: counts[v])
    h = -sum(c / n * math.log2(c / n) for c in counts if c)
    nb = (counts[123] + counts[124] + counts[126] + counts[127]) / 4
    return {
        "min": present[0], "max": present[-1], "distinct": len(present),
        "top_value": top, "top_fraction": counts[top] / n, "entropy_bits": h,
        "mean": sum(v * counts[v] for v in range(256)) / n,
        "zero_fraction": counts[0] / n,
        "v125_fraction": counts[125] / n,
        "v125_over_neighbours": (counts[125] / nb) if nb else None,
    }


def sample_rel(z):
    return f"samples/{DATASET_ID}/{SERIES_ID}/z{z:03d}.bin"


def check_selection(sections):
    if list(sections) != SECTIONS:
        raise SystemExit(f"FATAL: table sections {list(sections)} != expected {SECTIONS}")


# ---------------------------------------------------------------- selftest
def cmd_selftest(args):
    """Canvas 13x9, chunk 4 -> 4x3 grid with 1-px-wide right and 1-px-tall bottom edge chunks."""
    geom = Geom(13, 9, 4)

    def f(x, y):
        # non-zero inside a slanted region, zero canvas elsewhere
        if 2 <= y <= 7 and 3 + (y >= 6) <= x <= 11:
            return 1 + (x * 7 + y * 31 + (x * y) % 13) % 250
        return 0

    work = tempfile.mkdtemp(prefix="n2u_selftest_", dir=args.workdir)
    table = []
    for z in (5,):
        for (x0, y0) in geom.grid:
            x1, y1 = min(x0 + 4, 13), min(y0 + 4, 9)
            arr = bytes(f(x0 + x, y0 + y) for y in range(y1 - y0) for x in range(x1 - x0))  # x fastest
            key = f"{x0}-{x1}_{y0}-{y1}_{z}-{z + 1}"
            blob = gzip.compress(arr, mtime=0)
            open(os.path.join(work, key + ".gz"), "wb").write(blob)
            table.append((key, len(blob), hashlib.md5(blob).hexdigest()))
    secs = table_sections(table, geom)
    assert list(secs) == [5]
    assert decoded_size("12-13_8-9_5-6", geom) == 1 and decoded_size("0-4_8-9_5-6", geom) == 4
    can = assemble(lambda k: load_chunk(chunk_file(work, k), decoded_size(k, geom)), secs[5], geom)
    assert bytes(can) == bytes(f(x, y) for y in range(9) for x in range(13)), "assembly mismatch"
    box = bbox(can, 13, 9)
    assert box == (3, 12, 2, 8), box
    out = crop(can, 13, box)
    assert out == bytes(f(x, y) for y in range(2, 8) for x in range(3, 12)), "crop mismatch"
    # rotated-edge corner zeros inside the box are kept
    assert out[(6 - 2) * 9 + 0] == 0
    # a C-order (y fastest) reading of a non-square chunk would differ
    key = secs[5][(4, 4)]
    data = load_chunk(chunk_file(work, key), 16)
    assert data[1] == f(5, 4) and data[1] != f(4, 5)
    # an incomplete grid is rejected
    try:
        table_sections(table[:-1], geom)
        raise AssertionError("incomplete grid accepted")
    except SystemExit:
        pass
    # bad geometry keys are rejected
    for bad in ("1-5_0-4_5-6", "8-12_0-4_5-7", "12-14_0-4_5-6"):
        try:
            geom.check_key(bad)
            raise AssertionError(f"bad key {bad} accepted")
        except SystemExit:
            pass
    # decoded-payload fallback: .raw read as-is and must have the exact size
    rawp = os.path.join(work, "fallback.raw")
    open(rawp, "wb").write(data)
    assert load_chunk(rawp, 16) == data
    open(rawp, "wb").write(data[:-1])
    try:
        load_chunk(rawp, 16)
        raise AssertionError("short .raw payload accepted")
    except SystemExit:
        pass
    bad = os.path.join(work, "bad.gz")
    open(bad, "wb").write(b"\x00" * 16)
    try:
        load_chunk(bad, 16)
        raise AssertionError("non-gzip payload accepted")
    except SystemExit:
        pass
    # independent verify-side bbox agrees
    assert verify_bbox(memoryview(can), 13, 9) == box
    for name in os.listdir(work):
        os.remove(os.path.join(work, name))
    os.rmdir(work)
    print("selftest_ok: Fortran-order chunks incl. edge chunks, grid assembly, tight non-zero bbox crop, gzip/.raw checks")


# ---------------------------------------------------------------- validate
def cmd_validate(args):
    table = read_table(args.table)
    check_selection(table_sections(table))
    n = stored = n_raw = 0
    lines = ["key\tform\tdecoded_sha256\n"]
    for key, size, _md5 in table:
        path = chunk_file(args.chunk_dir, key)
        if path.endswith(".gz"):
            if os.path.getsize(path) != size:
                raise SystemExit(f"FATAL: {key} stored size mismatch")
        else:
            n_raw += 1
        stored += os.path.getsize(path)
        data = load_chunk(path, decoded_size(key))
        lines.append(f"{key}\t{path.rsplit('.', 1)[1]}\t{hashlib.sha256(data).hexdigest()}\n")
        n += 1
    with open(args.sha_out + ".part", "w") as fh:
        fh.writelines(lines)
    os.replace(args.sha_out + ".part", args.sha_out)
    if n_raw:
        print(f"WARNING: {n_raw} chunks arrived decoded (.raw); integrity for them is decoded size + local SHA-256 only")
    print(f"validate_ok chunks={n} raw_fallback={n_raw} local_bytes={stored} sha_table={args.sha_out}")


# ---------------------------------------------------------------- build
def cmd_build(args):
    table = read_table(args.table)
    secs = table_sections(table)
    check_selection(secs)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".part"):
            os.remove(os.path.join(out_dir, name))
    index_rows, stats_rows = [], []
    total = 0
    for z, grid in secs.items():
        can = assemble(lambda k: load_chunk(chunk_file(args.chunk_dir, k), decoded_size(k)), grid)
        canvas_zero = can.count(0) / len(can)
        box = bbox(can, NX, NY)
        buf = crop(can, NX, box)
        del can
        x0, x1, y0, y1 = box
        st = value_stats(buf)
        if st["top_fraction"] >= FILL_MAX:
            raise SystemExit(f"FATAL: section z={z} has value {st['top_value']} at {st['top_fraction']:.3f} >= {FILL_MAX}")
        if st["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"FATAL: section z={z} has only {st['distinct']} distinct values")
        total += len(buf)
        if total > MAX_TOTAL:
            raise SystemExit(f"FATAL: realized output exceeds {MAX_TOTAL} bytes at z={z}")
        rel = sample_rel(z)
        tmp = os.path.join(args.data_root, rel + ".part")
        with open(tmp, "wb") as fh:
            fh.write(buf)
        os.replace(tmp, os.path.join(args.data_root, rel))
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(buf), "value_count": len(buf),
            "shape": [y1 - y0, x1 - x0], "axes": ["y", "x"], "z_index": z,
            "canvas_bbox_xxyy": [x0, x1, y0, y1],
            "min": st["min"], "max": st["max"], "sha256": hashlib.sha256(buf).hexdigest(),
        })
        stats_rows.append({"z": z, "bbox_xxyy": [x0, x1, y0, y1], "canvas_zero_fraction": round(canvas_zero, 4),
                           **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()}})
        print(f"section z={z} bbox x{x0}:{x1} y{y0}:{y1} ({x1 - x0}x{y1 - y0}) canvas_zero={canvas_zero:.3f} "
              f"min={st['min']} max={st['max']} distinct={st['distinct']} top={st['top_value']}@{st['top_fraction']:.3f} "
              f"zero_in_box={st['zero_fraction']:.4f} v125={st['v125_fraction']:.4f} "
              f"(x{st['v125_over_neighbours'] or 0:.2f} vs 123/124/126/127) H0={st['entropy_bits']:.3f} mean={st['mean']:.2f}")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".part", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w") as fh:
        json.dump({"sections": stats_rows, "sample_count": len(index_rows), "total_size_bytes": total}, fh, indent=1)
    print(f"build_ok samples={len(index_rows)} bytes={total}")


# ---------------------------------------------------------------- verify
def verify_bbox(mv, nx, ny):
    """Independent bbox: regex search for the first non-zero byte from each side."""
    rows = []
    xs, xe = nx, 0
    for y in range(ny):
        row = bytes(mv[y * nx:(y + 1) * nx])
        m = NONZERO.search(row)
        if m is None:
            continue
        rows.append(y)
        xs = min(xs, m.start())
        xe = max(xe, nx - NONZERO.search(row[::-1]).start())
    return xs, xe, rows[0], rows[-1] + 1


def cmd_verify(args):
    table = read_table(args.table)
    secs = table_sections(table)
    check_selection(secs)
    idx = [json.loads(l) for l in open(args.index) if l.strip()]
    if len(idx) != len(secs):
        raise SystemExit(f"FATAL: index has {len(idx)} rows, expected {len(secs)}")
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        raise SystemExit("FATAL: duplicate sample_path in index")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(os.path.basename(sample_rel(z)) for z in secs):
        raise SystemExit(f"FATAL: files in sample dir do not match the selection: {on_disk}")
    sha_ref = {}
    for line in open(args.sha_table):
        k, _form, h = line.rstrip("\n").split("\t")
        if k != "key":
            sha_ref[k] = h
    if set(sha_ref) != {k for k, _, _ in table}:
        raise SystemExit("FATAL: decoded-chunk SHA-256 table does not match the pinned key set")
    rng = random.Random(19861125)
    digests = set()
    total = 0
    for z, grid in secs.items():
        rel = sample_rel(z)
        r = by_path.get(rel)
        if r is None:
            raise SystemExit(f"FATAL: {rel} missing from index")
        path = os.path.join(args.data_root, rel)
        buf = open(path, "rb").read()
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(buf),
                "value_count": len(buf), "z_index": z}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"FATAL: {rel} index field {k}={r.get(k)!r}, expected {v!r}")
        # independent re-derivation: zlib (not gzip module), memoryview strided copy
        can = bytearray(NX * NY)
        mvc = memoryview(can)
        for (cx, cy), key in grid.items():
            (x0, x1), (y0, y1), _ = [tuple(map(int, p.split("-"))) for p in key.split("_")]
            w, h = x1 - x0, y1 - y0
            cpath = chunk_file(args.chunk_dir, key)
            raw = open(cpath, "rb").read()
            data = raw if cpath.endswith(".raw") else zlib.decompress(raw, 16 + zlib.MAX_WBITS)
            if len(data) != w * h:
                raise SystemExit(f"FATAL: chunk {key} decodes to {len(data)} bytes, expected {w * h}")
            if hashlib.sha256(data).hexdigest() != sha_ref[key]:
                raise SystemExit(f"FATAL: chunk {key} decoded SHA-256 differs from the download-time table")
            dm = memoryview(data)
            for y in range(h):
                o = (y0 + y) * NX + x0
                mvc[o:o + w] = dm[y * w:(y + 1) * w]
            chunk_pts = [(rng.randrange(w), rng.randrange(h)) for _ in range(64)]
            chunk_pts.append((w - 1, h - 1))
            for x, y in chunk_pts:
                gx_, gy_ = x0 + x, y0 + y
                bx0, bx1, by0, by1 = r["canvas_bbox_xxyy"]
                got = buf[(gy_ - by0) * (bx1 - bx0) + (gx_ - bx0)] if (bx0 <= gx_ < bx1 and by0 <= gy_ < by1) else 0
                if got != data[x + w * y]:
                    raise SystemExit(f"FATAL: point mismatch z={z} chunk={key} x={x} y={y}")
        box = verify_bbox(mvc, NX, NY)
        if list(box) != r.get("canvas_bbox_xxyy"):
            raise SystemExit(f"FATAL: {rel} bbox {box} != index {r.get('canvas_bbox_xxyy')}")
        bx0, bx1, by0, by1 = box
        if r.get("shape") != [by1 - by0, bx1 - bx0] or len(buf) != (by1 - by0) * (bx1 - bx0):
            raise SystemExit(f"FATAL: {rel} shape/size mismatch")
        rebuilt = b"".join(mvc[y * NX + bx0:y * NX + bx1] for y in range(by0, by1))
        if rebuilt != buf:
            raise SystemExit(f"FATAL: {rel} differs from re-derived section")
        # outside the box the canvas is all zero (independent count)
        if can.count(0) - buf.count(0) != len(can) - len(buf):
            raise SystemExit(f"FATAL: z={z} non-zero pixels outside the crop box")
        del can, mvc
        sha = hashlib.sha256(buf).hexdigest()
        if r.get("sha256") != sha:
            raise SystemExit(f"FATAL: {rel} sha256 differs from index")
        if sha in digests:
            raise SystemExit(f"FATAL: {rel} duplicates another section")
        digests.add(sha)
        st = value_stats(buf)
        if (r.get("min"), r.get("max")) != (st["min"], st["max"]):
            raise SystemExit(f"FATAL: {rel} index min/max mismatch")
        if st["min"] == st["max"]:
            raise SystemExit(f"FATAL: {rel} is constant")
        if st["top_fraction"] >= FILL_MAX:
            raise SystemExit(f"FATAL: {rel} value {st['top_value']} fills {st['top_fraction']:.3f}")
        if st["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"FATAL: {rel} only {st['distinct']} distinct values")
        W, H = bx1 - bx0, by1 - by0
        half = min(512, W // 4, H // 4)
        ctr = b"".join(buf[y * W + W // 2 - half:y * W + W // 2 + half] for y in range(H // 2 - half, H // 2 + half))
        cst = value_stats(ctr)
        if cst["distinct"] < MIN_DISTINCT or cst["top_fraction"] >= 0.5:
            raise SystemExit(f"FATAL: {rel} centre region is degenerate")
        total += len(buf)
        print(f"verify z={z} ok {W}x{H} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"top={st['top_value']}@{st['top_fraction']:.3f} zero_in_box={st['zero_fraction']:.4f}")
    if total > MAX_TOTAL:
        raise SystemExit(f"FATAL: realized {total} bytes exceeds {MAX_TOTAL}")
    if args.expect_samples is not None:
        if len(secs) != args.expect_samples or total != args.expect_bytes:
            raise SystemExit(f"FATAL: realized {len(secs)} samples / {total} bytes != manifest "
                             f"{args.expect_samples} / {args.expect_bytes}")
    print(f"verify_ok samples={len(secs)} bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("selftest"); p.add_argument("--workdir", required=True)
    p = sub.add_parser("validate"); p.add_argument("--table", required=True); p.add_argument("--chunk-dir", required=True)
    p.add_argument("--sha-out", required=True)
    p = sub.add_parser("decoded-size"); p.add_argument("key")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--table", required=True)
        p.add_argument("--chunk-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--sha-table", required=True)
            p.add_argument("--expect-samples", type=int)
            p.add_argument("--expect-bytes", type=int)
    args = ap.parse_args()
    if args.cmd == "selftest":
        os.makedirs(args.workdir, exist_ok=True)
    if args.cmd == "decoded-size":
        print(decoded_size(args.key))
        return
    {"selftest": cmd_selftest, "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
