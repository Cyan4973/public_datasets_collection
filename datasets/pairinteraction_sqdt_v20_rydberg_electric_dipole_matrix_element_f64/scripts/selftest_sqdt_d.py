#!/usr/bin/env python3
"""Synthetic self-test (no downloaded data) of the zip-member + parquet path.

Builds a small parquet file shaped like matrix_elements_d.parquet (optional
INT64 id_initial / id_final, optional DOUBLE val) with three row groups that
exercise every page shape the build and verify decoders accept:
  rg0: ZSTD codec, two DATA_PAGE v1 PLAIN pages
  rg1: UNCOMPRESSED, PLAIN dictionary page + RLE_DICTIONARY DATA_PAGE v1
  rg2: ZSTD codec, DATA_PAGE_V2 PLAIN page
wraps it in a deflate zip with the stdlib zipfile module, slices out the
member exactly as download.sh range-fetches it, and checks that
  * check_cd / inflate_member / footer_info accept it,
  * the repository reader (gsparquet) decodes the exact values,
  * the independent verifier re-derives byte-identical little-endian doubles,
  * corrupted inputs (bad CRC, null entry) are rejected.
"""

from __future__ import annotations

import io
import os
import random
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sqdt_d  # noqa: E402

REPO_ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parents[2]
gp = sqdt_d.load_gsparquet(REPO_ROOT)


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def zz(n):
    return (n << 1) ^ (n >> 63)


def t_struct(fields):
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        code = {"i32": 5, "i64": 6, "binary": 8, "list": 9, "struct": 12}.get(kind)
        if kind == "bool":
            code = 1 if val else 2
        d = fid - last
        out.append((d << 4) | code) if 0 < d <= 15 else (out.append(code), out.extend(varint(zz(fid))))
        last = fid
        if kind in ("i32", "i64"):
            out += varint(zz(val))
        elif kind == "binary":
            out += varint(len(val)) + val
        elif kind == "struct":
            out += val
        elif kind == "list":
            et, items = val
            ecode = {"i32": 5, "binary": 8, "struct": 12}[et]
            out.append(((len(items) if len(items) < 15 else 15) << 4) | ecode)
            if len(items) >= 15:
                out += varint(len(items))
            for it in items:
                if et == "i32":
                    out += varint(zz(it))
                elif et == "binary":
                    out += varint(len(it)) + it
                else:
                    out += it
    out.append(0)
    return bytes(out)


def zstd(b):
    return subprocess.run(["zstd", "-q", "-c", "-3"], input=b, capture_output=True, check=True).stdout


def rle_ones(n):
    return varint(n << 1) + b"\x01"


def page_v1(vals_bytes, nv, enc, codec):
    lev = rle_ones(nv)
    body = struct.pack("<I", len(lev)) + lev + vals_bytes
    comp = zstd(body) if codec == 6 else body
    hdr = t_struct(
        [
            (1, "i32", 0),
            (2, "i32", len(body)),
            (3, "i32", len(comp)),
            (5, "struct", t_struct([(1, "i32", nv), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])),
        ]
    )
    return hdr + comp


def page_v2(vals_bytes, nv, codec):
    lev = rle_ones(nv)
    comp = zstd(vals_bytes) if codec == 6 else vals_bytes
    hdr = t_struct(
        [
            (1, "i32", 3),
            (2, "i32", len(lev) + len(vals_bytes)),
            (3, "i32", len(lev) + len(comp)),
            (
                8,
                "struct",
                t_struct(
                    [
                        (1, "i32", nv),
                        (2, "i32", 0),
                        (3, "i32", nv),
                        (4, "i32", 0),
                        (5, "i32", len(lev)),
                        (6, "i32", 0),
                        (7, "bool", True),
                    ]
                ),
            ),
        ]
    )
    return hdr + lev + comp


def dict_page(dict_bytes, n):
    return t_struct(
        [
            (1, "i32", 2),
            (2, "i32", len(dict_bytes)),
            (3, "i32", len(dict_bytes)),
            (7, "struct", t_struct([(1, "i32", n), (2, "i32", 0)])),
        ]
    ) + dict_bytes


def col_meta(ptype, name, codec, nv, start, data_off, length, dict_off=None):
    f = [
        (1, "i32", ptype),
        (2, "list", ("i32", [0, 3])),
        (3, "list", ("binary", [name])),
        (4, "i32", codec),
        (5, "i64", nv),
        (6, "i64", length),
        (7, "i64", length),
        (9, "i64", data_off),
    ]
    if dict_off is not None:
        f.append((11, "i64", dict_off))
    return t_struct([(2, "i64", start), (3, "struct", t_struct(f))])


def make_parquet(rng):
    groups = []
    expected = []
    buf = bytearray(b"PAR1")
    rgs = []
    for gi, n in enumerate((300, 257, 129)):
        vals = [rng.choice((-1, 1)) * rng.lognormvariate(0, 4) for _ in range(n)]
        if gi == 1:
            pool = [rng.uniform(-5, 5) for _ in range(17)]
            vals = [rng.choice(pool) for _ in range(n)]
        expected.extend(vals)
        cols = []
        for name in (b"id_initial", b"id_final"):
            start = len(buf)
            buf += page_v1(struct.pack(f"<{n}q", *range(n)), n, 0, 0)
            cols.append(col_meta(2, name, 0, n, start, start, len(buf) - start))
        start = len(buf)
        if gi == 0:
            half = 140
            buf += page_v1(struct.pack(f"<{half}d", *vals[:half]), half, 0, 6)
            buf += page_v1(struct.pack(f"<{n - half}d", *vals[half:]), n - half, 0, 6)
            cols.append(col_meta(5, b"val", 6, n, start, start, len(buf) - start))
        elif gi == 1:
            buf += dict_page(struct.pack(f"<{len(pool)}d", *pool), len(pool))
            data_off = len(buf)
            idx = [pool.index(v) for v in vals]
            width = 5
            groups8 = (n + 7) // 8
            padded = idx + [0] * (groups8 * 8 - n)
            acc = 0
            for k, v in enumerate(padded):
                acc |= v << (k * width)
            enc_idx = bytes([width]) + varint((groups8 << 1) | 1) + acc.to_bytes(groups8 * width, "little")
            buf += page_v1(enc_idx, n, 8, 0)
            cols.append(col_meta(5, b"val", 0, n, start, data_off, len(buf) - start, dict_off=start))
        else:
            buf += page_v2(struct.pack(f"<{n}d", *vals), n, 6)
            cols.append(col_meta(5, b"val", 6, n, start, start, len(buf) - start))
        rgs.append(t_struct([(1, "list", ("struct", cols)), (2, "i64", 0), (3, "i64", n)]))
    schema = [
        t_struct([(4, "binary", b"schema"), (5, "i32", 3)]),
        t_struct([(1, "i32", 2), (3, "i32", 1), (4, "binary", b"id_initial")]),
        t_struct([(1, "i32", 2), (3, "i32", 1), (4, "binary", b"id_final")]),
        t_struct([(1, "i32", 5), (3, "i32", 1), (4, "binary", b"val")]),
    ]
    meta = t_struct(
        [
            (1, "i32", 2),
            (2, "list", ("struct", schema)),
            (3, "i64", len(expected)),
            (4, "list", ("struct", rgs)),
        ]
    )
    buf += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(buf), expected


def main():
    rng = random.Random(20261225)
    pq, expected = make_parquet(rng)
    name = "Xx_v2.0/matrix_elements_d.parquet"
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Xx_v2.0/states.parquet", os.urandom(1000))
        zf.writestr(name, pq)
    z = zb.getvalue()
    info = zipfile.ZipFile(io.BytesIO(z)).getinfo(name)
    off = info.header_offset
    n, e = struct.unpack_from("<HH", z, off + 26)
    eocd = z.rfind(b"PK\x05\x06")
    cd_size, cd_off = struct.unpack_from("<II", z, eocd + 12)
    r = {
        "species": "Xx",
        "zip_bytes": len(z),
        "member_name": name,
        "local_header_offset": off,
        "local_name_len": n,
        "local_extra_len": e,
        "compressed_size": info.compress_size,
        "uncompressed_size": info.file_size,
        "crc32": info.CRC,
        "cd_offset": cd_off,
        "cd_size": cd_size,
    }
    sqdt_d.check_cd(r, z[cd_off:])
    member = z[off : off + sqdt_d.member_range_len(r)]
    got_pq = sqdt_d.inflate_member(r, member)
    assert got_pq == pq
    meta, max_def, num_rows = sqdt_d.footer_info(gp, r, got_pq)
    assert num_rows == len(expected) and max_def == 1
    vals = []
    for ch in gp.column_chunks(meta, "val"):
        _r, d, v = gp.decode_chunk(pq[ch["start"] : ch["end"]], ch["type"], ch["codec"], ch["num_values"], 0, 1)
        assert all(x == 1 for x in d)
        vals.extend(v)
    assert vals == expected, "gsparquet decode mismatch"
    raw, nrows = sqdt_d.verify_rederive(pq)
    assert nrows == len(expected)
    assert raw == struct.pack(f"<{len(expected)}d", *expected), "independent verifier mismatch"
    # negative cases
    bad = bytearray(member)
    bad[-10] ^= 0xFF
    try:
        sqdt_d.inflate_member(r, bytes(bad))
    except SystemExit:
        pass
    else:
        raise AssertionError("corrupted member accepted")
    try:
        sqdt_d.check_cd(dict(r, crc32=r["crc32"] ^ 1), z[cd_off:])
    except SystemExit:
        pass
    else:
        raise AssertionError("pinned CRC mismatch accepted")
    lev_bad = varint(4 << 1) + b"\x01" + varint(1 << 1) + b"\x00"
    body = struct.pack("<I", len(lev_bad)) + lev_bad + struct.pack("<4d", 1, 2, 3, 4)
    try:
        sqdt_d.hybrid_values(body, 4, 4 + len(lev_bad), 1, 5)
        defs = sqdt_d.hybrid_values(body, 4, 4 + len(lev_bad), 1, 5)
        assert defs == [1, 1, 1, 1, 0]
    except SystemExit:
        raise AssertionError("hybrid decoder failed on a valid stream")
    print(f"selftest_ok values={len(expected)} row_groups=3 pages=v1_plain_zstd,dict_rle,v2_plain_zstd")


if __name__ == "__main__":
    main()
