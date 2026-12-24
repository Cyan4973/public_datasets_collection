#!/usr/bin/env python3
"""Assemble whole XY slices of the Kuan/Phelps 2020 XNH fly-brain volume.

Source: Neuroglancer precomputed layer drBrain_120nm_rec, scale
120.0_120.0_120.0 (uint8, 1 channel, encoding "raw", chunk 512x512x16,
volume 3584x3584x3200). Each chunk object is stored gzip-compressed; the raw
payload is the Fortran-order array (x, y, z, c): byte index
x + 512*(y + 512*z) within a chunk.

Subcommands (pure standard library):
  selftest  synthetic chunk grid with known coordinates -> assembler round trip
  validate  every pinned chunk gunzips to exactly 512*512*16 bytes (download.sh)
  build     write one 3200x3200 uint8 slice per selected (row, offset): the
            3584x3584 chunk-grid plane cropped to the reconstructed extent
            (x, y < 3200); the cropped margin must be all zero (chunk-grid pad)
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
import sys
import tempfile
import zlib

DATASET_ID = "bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8"
SERIES_ID = "xnh_drosophila_brain_120nm_slice_u8"
CX, CY, CZ = 512, 512, 16
NX, NY = 3584, 3584
GX, GY = NX // CX, NY // CY
CHUNK_BYTES = CX * CY * CZ
FULL_BYTES = NX * NY
OX, OY = 3200, 3200  # reconstructed extent; x >= 3200 or y >= 3200 is zero pad to the 512 grid
SLICE_BYTES = OX * OY
OFFSETS = (0, 8)  # z offsets kept inside each 16-deep chunk row
N_ROWS = 20
FILL_MAX = 0.80   # a slice with one value at >= 80% of voxels is degenerate
MIN_DISTINCT = 64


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


def parse_key(key):
    (x0, x1), (y0, y1), (z0, z1) = [tuple(map(int, p.split("-"))) for p in key.split("_")]
    return x0, x1, y0, y1, z0, z1


def table_rows(table, cx=None, cy=None, cz=None, gx=None, gy=None):
    """Group pinned keys by z row; each row must hold the full gx*gy grid."""
    cx, cy, cz, gx, gy = cx or CX, cy or CY, cz or CZ, gx or GX, gy or GY
    by_z = collections.defaultdict(dict)
    for key, _size, _md5 in table:
        x0, x1, y0, y1, z0, z1 = parse_key(key)
        if (x1 - x0, y1 - y0, z1 - z0) != (cx, cy, cz) or x0 % cx or y0 % cy or z0 % cz:
            raise SystemExit(f"FATAL: unexpected chunk geometry {key}")
        by_z[z0][(x0 // cx, y0 // cy)] = key
    for z0, grid in by_z.items():
        if set(grid) != {(i, j) for i in range(gx) for j in range(gy)}:
            raise SystemExit(f"FATAL: incomplete chunk row z0={z0}")
    return dict(sorted(by_z.items()))


def chunk_file(chunk_dir, key):
    """<key>.gz (stored gzip, MD5-pinned) or, as a fallback, <key>.raw (decoded payload)."""
    gz = os.path.join(chunk_dir, key + ".gz")
    raw = os.path.join(chunk_dir, key + ".raw")
    has_gz, has_raw = os.path.exists(gz), os.path.exists(raw)
    if has_gz == has_raw:
        raise SystemExit(f"FATAL: chunk {key}: expected exactly one of .gz/.raw (gz={has_gz}, raw={has_raw})")
    return gz if has_gz else raw


def load_chunk(path, expect_bytes=None):
    expect_bytes = expect_bytes or CHUNK_BYTES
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


def assemble_row(get_chunk, grid, offsets, cx=None, cy=None, cz=None, gx=None, gy=None):
    """Copy plane z=off of every chunk of one row into slices (y outer, x inner)."""
    cx, cy, cz, gx, gy = cx or CX, cy or CY, cz or CZ, gx or GX, gy or GY
    nx = cx * gx
    slices = {off: bytearray(nx * cy * gy) for off in offsets}
    plane = cx * cy
    for (i, j), key in sorted(grid.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        data = get_chunk(key)
        for off in offsets:
            dst = slices[off]
            base = off * plane
            for y in range(cy):
                src = base + y * cx
                d = (j * cy + y) * nx + i * cx
                dst[d:d + cx] = data[src:src + cx]
    return slices


def crop_slice(full, nx, ny, ox, oy):
    """Return the ox*oy top-left block of an nx*ny plane; the margin must be all zero."""
    full = bytes(full)
    if len(full) != nx * ny:
        raise SystemExit(f"FATAL: plane has {len(full)} bytes, expected {nx * ny}")
    out = bytearray(ox * oy)
    for y in range(ny):
        row = full[y * nx:(y + 1) * nx]
        pad = row[ox:] if y < oy else row
        if pad.count(0) != len(pad):
            raise SystemExit(f"FATAL: non-zero voxel in the chunk-grid pad at row y={y}")
        if y < oy:
            out[y * ox:(y + 1) * ox] = row[:ox]
    return bytes(out)


def value_stats(buf):
    counts = [0] * 256
    # bytes.count per value is fast enough (256 C-level scans of 12.8 MB)
    for v in range(256):
        counts[v] = buf.count(v)
    n = len(buf)
    present = [v for v in range(256) if counts[v]]
    top = max(range(256), key=lambda v: counts[v])
    h = -sum(c / n * math.log2(c / n) for c in counts if c)
    return {
        "min": present[0], "max": present[-1], "distinct": len(present),
        "top_value": top, "top_fraction": counts[top] / n, "entropy_bits": h,
        "mean": sum(v * counts[v] for v in range(256)) / n,
    }


def sample_rel(z):
    return f"samples/{DATASET_ID}/{SERIES_ID}/z{z:04d}.bin"


def selected_slices(rows):
    if len(rows) != N_ROWS:
        raise SystemExit(f"FATAL: expected {N_ROWS} chunk rows in table, got {len(rows)}")
    return [(z0, off, z0 + off) for z0 in rows for off in OFFSETS]


# ---------------------------------------------------------------- selftest
def cmd_selftest(args):
    """Small synthetic grid: chunk 5x3x4, grid 3x2, values f(x,y,z) in absolute coords."""
    cx, cy, cz, gx, gy = 5, 3, 4, 3, 2
    nx = cx * gx

    def f(x, y, z):
        return (x * 7 + y * 31 + z * 101 + (x * y) % 13) % 251

    work = tempfile.mkdtemp(prefix="xnh_selftest_", dir=args.workdir)
    table = []
    for z0 in (0, cz):
        for j in range(gy):
            for i in range(gx):
                x0, y0 = i * cx, j * cy
                arr = bytearray(cx * cy * cz)
                for z in range(cz):
                    for y in range(cy):
                        for x in range(cx):
                            arr[x + cx * (y + cy * z)] = f(x0 + x, y0 + y, z0 + z)  # Fortran order
                key = f"{x0}-{x0 + cx}_{y0}-{y0 + cy}_{z0}-{z0 + cz}"
                blob = gzip.compress(bytes(arr), mtime=0)
                with open(os.path.join(work, key), "wb") as fh:
                    fh.write(blob)
                table.append((key, len(blob), hashlib.md5(blob).hexdigest()))
    rows = table_rows(table, cx, cy, cz, gx, gy)
    assert list(rows) == [0, cz]
    for z0, grid in rows.items():
        offs = (0, 1, cz - 1)
        sl = assemble_row(lambda k: load_chunk(os.path.join(work, k), cx * cy * cz), grid, offs, cx, cy, cz, gx, gy)
        for off in offs:
            exp = bytes(f(x, y, z0 + off) for y in range(cy * gy) for x in range(nx))
            assert bytes(sl[off]) == exp, f"slice mismatch z0={z0} off={off}"
            # independent per-voxel path (same as verify's point check)
            for (x, y) in [(0, 0), (nx - 1, cy * gy - 1), (cx, cy - 1), (cx - 1, cy)]:
                key = grid[(x // cx, y // cy)]
                data = load_chunk(os.path.join(work, key), cx * cy * cz)
                assert data[(x % cx) + cx * ((y % cy) + cy * off)] == sl[off][y * nx + x]
    # crop: margin must be zero, kept block must be exact
    full = bytearray(f(x, y, 7) if (x < nx - 2 and y < cy * gy - 1) else 0 for y in range(cy * gy) for x in range(nx))
    exp = bytes(f(x, y, 7) for y in range(cy * gy - 1) for x in range(nx - 2))
    assert crop_slice(full, nx, cy * gy, nx - 2, cy * gy - 1) == exp
    for bad_xy in [(nx - 1, 0), (0, cy * gy - 1), (nx - 2, cy * gy - 2)]:
        tampered = bytearray(full)
        tampered[bad_xy[1] * nx + bad_xy[0]] = 1
        try:
            crop_slice(tampered, nx, cy * gy, nx - 2, cy * gy - 1)
            raise AssertionError(f"non-zero pad voxel {bad_xy} accepted")
        except SystemExit:
            pass
    # a transposed (C-order) reading must differ, so the test really pins the layout
    key = rows[0][(0, 0)]
    data = load_chunk(os.path.join(work, key), cx * cy * cz)
    assert data[1] == f(1, 0, 0) and data[1] != f(0, 1, 0)
    # decoded-payload fallback: a .raw file is read as-is and must have the exact size
    rawp = os.path.join(work, "fallback.raw")
    open(rawp, "wb").write(data)
    assert load_chunk(rawp, cx * cy * cz) == data
    open(rawp, "wb").write(data[:-1])
    try:
        load_chunk(rawp, cx * cy * cz)
        raise AssertionError("short .raw payload accepted")
    except SystemExit:
        pass
    # a non-gzip payload must be rejected
    bad = os.path.join(work, "bad")
    open(bad, "wb").write(b"\x00" * (cx * cy * cz))
    try:
        load_chunk(bad, cx * cy * cz)
        raise AssertionError("non-gzip payload accepted")
    except SystemExit:
        pass
    for name in os.listdir(work):
        os.remove(os.path.join(work, name))
    os.rmdir(work)
    print("selftest_ok: Fortran-order chunk layout, 3x2 grid assembly, point decoder, zero-pad crop, gzip rejection")


# ---------------------------------------------------------------- validate
def cmd_validate(args):
    table = read_table(args.table)
    rows = table_rows(table)
    selected_slices(rows)
    n = 0
    stored = 0
    n_raw = 0
    lines = ["key\tform\tdecoded_sha256\n"]
    for key, size, _md5 in table:
        path = chunk_file(args.chunk_dir, key)
        if path.endswith(".gz"):
            if os.path.getsize(path) != size:
                raise SystemExit(f"FATAL: {key} stored size mismatch")
            stored += size
        else:
            n_raw += 1
            stored += os.path.getsize(path)
        data = load_chunk(path)
        lines.append(f"{key}\t{path.rsplit('.', 1)[1]}\t{hashlib.sha256(data).hexdigest()}\n")
        n += 1
    with open(args.sha_out + ".part", "w") as fh:
        fh.writelines(lines)
    os.replace(args.sha_out + ".part", args.sha_out)
    if n_raw:
        print(f"WARNING: {n_raw} chunks arrived decoded (.raw); integrity for them is decoded size + local SHA-256 only")
    print(f"validate_ok chunks={n} raw_fallback={n_raw} local_bytes={stored} decoded_bytes={n * CHUNK_BYTES} sha_table={args.sha_out}")


# ---------------------------------------------------------------- build
def cmd_build(args):
    table = read_table(args.table)
    rows = table_rows(table)
    sel = selected_slices(rows)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    stats_rows = []
    for z0, grid in rows.items():
        sl = assemble_row(lambda k: load_chunk(chunk_file(args.chunk_dir, k)), grid, OFFSETS)
        for off in OFFSETS:
            z = z0 + off
            buf = crop_slice(sl[off], NX, NY, OX, OY)
            st = value_stats(buf)
            if st["top_fraction"] >= FILL_MAX:
                raise SystemExit(f"FATAL: slice z={z} has value {st['top_value']} at {st['top_fraction']:.3f} >= {FILL_MAX}")
            if st["distinct"] < MIN_DISTINCT:
                raise SystemExit(f"FATAL: slice z={z} has only {st['distinct']} distinct values")
            rel = sample_rel(z)
            tmp = os.path.join(args.data_root, rel + ".part")
            with open(tmp, "wb") as fh:
                fh.write(buf)
            os.replace(tmp, os.path.join(args.data_root, rel))
            sha = hashlib.sha256(buf).hexdigest()
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": SLICE_BYTES, "value_count": SLICE_BYTES,
                "shape": [OY, OX], "axes": ["y", "x"], "z_index": z, "chunk_row_z0": z0,
                "min": st["min"], "max": st["max"], "sha256": sha,
            })
            stats_rows.append({"z": z, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()}})
            print(f"slice z={z} min={st['min']} max={st['max']} distinct={st['distinct']} "
                  f"top={st['top_value']}@{st['top_fraction']:.3f} H0={st['entropy_bits']:.3f} mean={st['mean']:.2f}")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".part", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w") as fh:
        json.dump({"slices": stats_rows, "sample_count": len(index_rows),
                   "total_size_bytes": len(index_rows) * SLICE_BYTES}, fh, indent=1)
    print(f"build_ok samples={len(index_rows)} bytes={len(index_rows) * SLICE_BYTES}")


# ---------------------------------------------------------------- verify
def cmd_verify(args):
    table = read_table(args.table)
    rows = table_rows(table)
    sel = selected_slices(rows)
    idx = [json.loads(l) for l in open(args.index) if l.strip()]
    if len(idx) != len(sel):
        raise SystemExit(f"FATAL: index has {len(idx)} rows, expected {len(sel)}")
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        raise SystemExit("FATAL: duplicate sample_path in index")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir) if n.endswith(".bin"))
    if on_disk != sorted(os.path.basename(sample_rel(z)) for _, _, z in sel):
        raise SystemExit("FATAL: sample files on disk do not match the selection")
    sha_ref = {}
    for line in open(args.sha_table):
        k, form, h = line.rstrip("\n").split("\t")
        if k != "key":
            sha_ref[k] = h
    if set(sha_ref) != {k for k, _, _ in table}:
        raise SystemExit("FATAL: decoded-chunk SHA-256 table does not match the pinned key set")
    rng = random.Random(20201224)
    digests = set()
    total = 0
    for z0, off, z in sel:
        rel = sample_rel(z)
        r = by_path.get(rel)
        if r is None:
            raise SystemExit(f"FATAL: {rel} missing from index")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": SLICE_BYTES,
                "value_count": SLICE_BYTES, "z_index": z}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"FATAL: {rel} index field {k}={r.get(k)!r}, expected {v!r}")
        path = os.path.join(args.data_root, rel)
        if os.path.getsize(path) != SLICE_BYTES:
            raise SystemExit(f"FATAL: {rel} has wrong size")
        buf = open(path, "rb").read()
        # independent re-derivation: decompress with zlib (not gzip module) and
        # rebuild the plane column-block by column-block with a strided copy
        grid = rows[z0]
        re_sl = bytearray(FULL_BYTES)
        for j in range(GY):
            for i in range(GX):
                cpath = chunk_file(args.chunk_dir, grid[(i, j)])
                raw = open(cpath, "rb").read()
                data = raw if cpath.endswith(".raw") else zlib.decompress(raw, 16 + zlib.MAX_WBITS)
                if len(data) != CHUNK_BYTES:
                    raise SystemExit(f"FATAL: chunk {grid[(i, j)]} decodes to {len(data)} bytes")
                if hashlib.sha256(data).hexdigest() != sha_ref[grid[(i, j)]]:
                    raise SystemExit(f"FATAL: chunk {grid[(i, j)]} decoded SHA-256 differs from the download-time table")
                plane = memoryview(data)[off * CX * CY:(off + 1) * CX * CY]
                start = (j * CY) * NX + i * CX
                for y in range(CY):
                    re_sl[start + y * NX:start + y * NX + CX] = plane[y * CX:(y + 1) * CX]
                # point checks straight from the Fortran-order formula
                for _ in range(64):
                    x, y = rng.randrange(CX), rng.randrange(CY)
                    gx_, gy_ = i * CX + x, j * CY + y
                    want_v = data[x + CX * (y + CY * off)]
                    got_v = buf[gy_ * OX + gx_] if (gx_ < OX and gy_ < OY) else 0
                    if got_v != want_v:
                        raise SystemExit(f"FATAL: point mismatch z={z} chunk={grid[(i, j)]} x={x} y={y}")
        # independent crop: margin all zero (bytes.strip-based), kept block via memoryview
        mv = memoryview(re_sl)
        if bytes(mv[OY * NX:]).strip(b"\x00") or any(bytes(mv[y * NX + OX:(y + 1) * NX]).strip(b"\x00") for y in range(OY)):
            raise SystemExit(f"FATAL: z={z} chunk-grid pad (x >= {OX} or y >= {OY}) is not all zero")
        if b"".join(mv[y * NX:y * NX + OX] for y in range(OY)) != buf:
            raise SystemExit(f"FATAL: {rel} differs from re-derived slice")
        # the crop is tight: the last kept row and column carry reconstruction data
        if not buf[(OY - 1) * OX:].strip(b"\x00") or not bytes(buf[OX - 1::OX]).strip(b"\x00"):
            raise SystemExit(f"FATAL: {rel} last kept row/column is all zero (crop not at the data extent)")
        sha = hashlib.sha256(buf).hexdigest()
        if r.get("sha256") != sha:
            raise SystemExit(f"FATAL: {rel} sha256 differs from index")
        if sha in digests:
            raise SystemExit(f"FATAL: {rel} duplicates another slice")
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
        # structural: the centre 1024x1024 must not be flat (tissue present)
        half = min(512, OX // 4, OY // 2)
        ctr = bytearray()
        for y in range(OY // 2 - half, OY // 2 + half):
            ctr += buf[y * OX + OX // 2 - half:y * OX + OX // 2 + half]
        cst = value_stats(bytes(ctr))
        if cst["distinct"] < MIN_DISTINCT or cst["top_fraction"] >= 0.5:
            raise SystemExit(f"FATAL: {rel} centre region is degenerate")
        total += len(buf)
        print(f"verify z={z} ok min={st['min']} max={st['max']} distinct={st['distinct']} top={st['top_fraction']:.3f}")
    if args.expect_samples is not None:
        if len(sel) != args.expect_samples or total != args.expect_bytes:
            raise SystemExit(f"FATAL: realized {len(sel)} samples / {total} bytes != manifest "
                             f"{args.expect_samples} / {args.expect_bytes}")
    print(f"verify_ok samples={len(sel)} bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("selftest"); p.add_argument("--workdir", required=True)
    p = sub.add_parser("validate"); p.add_argument("--table", required=True); p.add_argument("--chunk-dir", required=True)
    p.add_argument("--sha-out", required=True)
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
    {"selftest": cmd_selftest, "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
