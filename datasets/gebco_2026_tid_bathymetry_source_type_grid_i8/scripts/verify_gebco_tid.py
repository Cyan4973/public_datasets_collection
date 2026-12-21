#!/usr/bin/env python3
"""Independent verifier for gebco_2026_tid_bathymetry_source_type_grid_i8.

Shares no code with gebco_tid.py: it walks the zip with struct (EOCD, central
directory, local header), inflates the selected members with raw zlib, parses
the TIFF IFD and GeoTIFF georeferencing itself, re-derives each tile's row-major
int8 cell stream, and compares it byte-for-byte with the emitted sample. It
then re-checks the TID code set, histograms, regime sanity, index fields,
sha256, and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "gebco_2026_tid_bathymetry_source_type_grid_i8"
SERIES_ID = "gebco_2026_tid_cell_code_i8"
ZIP_NAME = "gebco_2026_tid_geotiff.zip"
ZIP_BYTES = 96_150_976
N = 21600
CODES = [0, 10, 11, 12, 13, 14, 15, 16, 17, 40, 41, 42, 43, 44, 45, 46, 47, 48, 70, 71, 72, 127]
TILES = {
    # label: (member name, CRC32, west, north)
    "n90.0_s0.0_w-90.0_e0.0": ("gebco_2026_tid_n90.0_s0.0_w-90.0_e0.0_geotiff.tif", 0xE56BFFD0, -90.0, 90.0),
    "n0.0_s-90.0_w90.0_e180.0": ("gebco_2026_tid_n0.0_s-90.0_w90.0_e180.0_geotiff.tif", 0x582D7DF8, 90.0, 0.0),
}
TIF_MEMBER_COUNT = 8


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def central_directory(blob: bytes) -> dict[str, tuple[int, int, int, int, int]]:
    eocd = blob.rfind(b"PK\x05\x06", max(0, len(blob) - 65557))
    if eocd < 0:
        fail("no end-of-central-directory record")
    _, _, _, _, total, cd_size, cd_off, _ = struct.unpack_from("<IHHHHIIH", blob, eocd)
    out = {}
    p = cd_off
    for _ in range(total):
        if blob[p : p + 4] != b"PK\x01\x02":
            fail("bad central directory signature")
        method, = struct.unpack_from("<H", blob, p + 10)
        crc, csize, usize = struct.unpack_from("<III", blob, p + 16)
        nlen, elen, clen = struct.unpack_from("<HHH", blob, p + 28)
        lho, = struct.unpack_from("<I", blob, p + 42)
        name = blob[p + 46 : p + 46 + nlen].decode("cp437")
        out[name] = (method, crc, csize, usize, lho)
        p += 46 + nlen + elen + clen
    if p != cd_off + cd_size:
        fail("central directory size mismatch")
    return out


def inflate_member(blob: bytes, entry: tuple[int, int, int, int, int]) -> bytes:
    method, crc, csize, usize, lho = entry
    if blob[lho : lho + 4] != b"PK\x03\x04" or method != 8:
        fail("bad local header or method")
    nlen, elen = struct.unpack_from("<HH", blob, lho + 26)
    start = lho + 30 + nlen + elen
    d = zlib.decompressobj(-15)
    data = d.decompress(blob[start : start + csize]) + d.flush()
    if not d.eof or len(data) != usize or zlib.crc32(data) != crc:
        fail("member inflate/CRC mismatch")
    return data


def ifd_values(tif: bytes) -> dict[int, tuple]:
    if tif[:4] != b"II*\x00":
        fail("not little-endian classic TIFF")
    off, = struct.unpack_from("<I", tif, 4)
    count, = struct.unpack_from("<H", tif, off)
    sizes = {1: (1, "B"), 2: (1, "s"), 3: (2, "H"), 4: (4, "I"), 12: (8, "d")}
    tags = {}
    for k in range(count):
        tag, typ, n = struct.unpack_from("<HHI", tif, off + 2 + 12 * k)
        if typ not in sizes:
            continue
        size, code = sizes[typ]
        pos = off + 2 + 12 * k + 8
        if size * n > 4:
            pos, = struct.unpack_from("<I", tif, pos)
        if typ == 2:
            tags[tag] = (tif[pos : pos + n].rstrip(b"\x00").decode("latin-1"),)
        else:
            tags[tag] = struct.unpack_from(f"<{n}{code}", tif, pos)
    return tags


def rederive(tif: bytes, west: float, north: float) -> list[memoryview]:
    t = ifd_values(tif)
    want = {256: (N,), 257: (N,), 258: (8,), 259: (1,), 277: (1,), 339: (2,)}
    for tag, val in want.items():
        if t.get(tag) != val:
            fail(f"TIFF tag {tag} = {t.get(tag)} != {val}")
    if t.get(42113) != ("127",):
        fail(f"GDAL_NODATA {t.get(42113)}")
    scale, tie = t.get(33550), t.get(33922)
    if not scale or abs(scale[0] - 1 / 240) > 1e-12 or abs(scale[1] - 1 / 240) > 1e-12:
        fail(f"pixel scale {scale}")
    # GDAL writes the origin with float64 round-off (e.g. 89.99999999999997,
    # 1.9e-15); a cell is 1/240 degree, so 1e-9 degree is far below one cell.
    if not tie or abs(tie[3] - west) > 1e-9 or abs(tie[4] - north) > 1e-9:
        fail(f"tie point {tie} does not match tile origin {west},{north}")
    rps = t.get(278, (N,))[0]
    offs, cnts = t[273], t[279]
    view = memoryview(tif)
    rows = []
    for i, (o, c) in enumerate(zip(offs, cnts)):
        nrows = min(rps, N - i * rps)
        if c != nrows * N or o + c > len(tif):
            fail(f"strip {i} bounds")
        rows.append(view[o : o + c])
    if sum(len(r) for r in rows) != N * N:
        fail("strip coverage")
    return rows


def selftest() -> None:
    import io
    import zipfile

    # Minimal synthetic GeoTIFF-like file with N replaced via a tiny grid check of helpers.
    payload = b"hello world" * 100
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.bin", payload)
        z.writestr("b.txt", b"x")
    blob = buf.getvalue()
    cd = central_directory(blob)
    assert set(cd) == {"a.bin", "b.txt"}
    assert inflate_member(blob, cd["a.bin"]) == payload
    # IFD parse on a hand-built TIFF with LONG offsets and SHORT counts.
    w = h = 3
    cells = bytes([0, 40, 11, 127, 70, 44, 10, 41, 0])
    entries = [(256, 3, 1, w), (257, 3, 1, h), (258, 3, 1, 8), (259, 3, 1, 1), (277, 3, 1, 1),
               (278, 3, 1, 1), (339, 3, 1, 2)]
    data_off = 8 + 2 + 12 * 12 + 4 + 92 + 16  # after IFD and its 92 bytes of out-of-line values
    tif = bytearray(b"II*\x00" + struct.pack("<I", 8))
    ents = bytearray()
    extra = bytearray()
    ext_base = 8 + 2 + 12 * 12 + 4
    for tag, typ, n, v in entries:
        ents += struct.pack("<HHIHH", tag, typ, n, v, 0)
    ents += struct.pack("<HHII", 273, 4, 3, ext_base)
    extra += struct.pack("<3I", data_off + 6, data_off, data_off + 3)  # shuffled strip order
    ents += struct.pack("<HHII", 279, 3, 3, ext_base + 12)
    extra += struct.pack("<3H", 3, 3, 3) + b"\x00\x00"
    ents += struct.pack("<HHII", 33550, 12, 3, ext_base + 20)
    extra += struct.pack("<3d", 1 / 240, 1 / 240, 0)
    ents += struct.pack("<HHII", 33922, 12, 6, ext_base + 44)
    extra += struct.pack("<6d", 0, 0, 0, -90.0, 90.0, 0)
    ents += struct.pack("<HHI", 42113, 2, 4) + b"127\x00"
    tif += struct.pack("<H", 12) + ents + b"\x00" * 4
    assert len(tif) == ext_base
    tif += extra
    assert len(tif) <= data_off
    tif += b"\x00" * (data_off - len(tif))
    tif += cells[3:6] + cells[6:9] + cells[0:3]
    global N
    saved, N = N, 3
    try:
        rows = rederive(bytes(tif), -90.0, 90.0)
        assert b"".join(bytes(r) for r in rows) == cells
        try:
            rederive(bytes(tif), 90.0, 0.0)
            raise AssertionError("wrong tile origin accepted")
        except SystemExit:
            pass
    finally:
        N = saved
    print("verify_selftest=ok")


def verify(data_root: Path, recipe_dir: Path) -> None:
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest series missing")
    series = series[0]
    zip_path = data_root / "downloads" / DATASET_ID / ZIP_NAME
    blob = zip_path.read_bytes()
    if len(blob) != ZIP_BYTES:
        fail("zip size")
    pinned = [r for r in manifest["resources"] if r["id"] == "tid_geotiff_zip"][0]
    if pinned.get("sha256") and hashlib.sha256(blob).hexdigest() != pinned["sha256"]:
        fail("zip sha256 differs from manifest pin")
    cd = central_directory(blob)
    if sum(1 for n in cd if n.endswith(".tif")) != TIF_MEMBER_COUNT:
        fail("zip does not list 8 TID tiles")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if sorted(r["tile"] for r in rows) != sorted(TILES):
        fail(f"index tiles {[r['tile'] for r in rows]}")
    total = 0
    digests = set()
    for row in rows:
        member, crc, west, north = TILES[row["tile"]]
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N * N, "value_count": N * N,
                  "source_member": member}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"index {row['tile']}: {k}={row.get(k)!r} != {v!r}")
        if cd[member][1] != crc:
            fail(f"{member}: central-directory CRC changed")
        tif = inflate_member(blob, cd[member])
        strips = rederive(tif, west, north)
        sample = data_root / row["sample_path"]
        if sample.stat().st_size != N * N:
            fail(f"{sample}: size")
        sha = hashlib.sha256()
        counts = dict.fromkeys(CODES, 0)
        drop = bytes(CODES)
        with sample.open("rb") as fh:
            for i, strip in enumerate(strips):
                got = fh.read(len(strip))
                if got != strip:
                    fail(f"{row['tile']}: strip {i} differs from re-derived TIFF rows")
                sha.update(got)
                if got.translate(None, drop):
                    fail(f"{row['tile']}: strip {i} has a value outside the TID code set")
            if fh.read(1):
                fail("sample longer than raster")
        data = sample.read_bytes()
        for c in CODES:
            counts[c] = data.count(bytes((c,)))
        del data
        if sum(counts.values()) != N * N:
            fail("histogram does not cover the raster")
        if sha.hexdigest() != row["sha256"]:
            fail(f"{row['tile']}: sha256")
        nz = {str(k): v for k, v in counts.items() if v}
        if nz != row["code_counts"]:
            fail(f"{row['tile']}: histogram differs from index")
        if counts[127] != row["nodata_count"]:
            fail("nodata count")
        top = max(counts.values()) / (N * N)
        if top >= 0.80:
            fail(f"{row['tile']}: one code fills {top:.3f}")
        if len(nz) < 6 or not any(counts[c] for c in range(10, 18)) or not any(counts[c] for c in range(40, 49)):
            fail(f"{row['tile']}: degenerate code mix")
        present = [k for k, v in counts.items() if v]
        if (min(present), max(present)) != (row["min"], row["max"]):
            fail("min/max")
        if row["sha256"] in digests:
            fail("duplicate samples")
        digests.add(row["sha256"])
        total += N * N
        print(f"tile_verified {row['tile']} top={top:.4f} distinct={len(nz)} nodata={counts[127]} sha256={row['sha256']}", flush=True)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary bytes exceed cap")
    print(f"verify_ok samples={len(rows)} total_bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("verify")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    else:
        verify(Path(a.data_dir), Path(a.recipe_dir))


if __name__ == "__main__":
    main()
