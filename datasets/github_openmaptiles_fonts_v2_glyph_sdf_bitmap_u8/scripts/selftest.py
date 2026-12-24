"""Self-test both decoders on synthetic glyph PBFs and a synthetic ZIP.

Covers multi-byte varints (ids > 127, bitmap lengths > 127), zigzag sint32
(negative left/top), glyphs without bitmap, gzip-wrapped PBFs, deflate and
stored ZIP members, and rejection of malformed inputs by both parsers.
"""
from __future__ import annotations

import gzip
import io
import random
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import omt_build as B  # noqa: E402
import omt_verify as V  # noqa: E402


def enc_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def fld(num: int, wire: int, val) -> bytes:
    key = enc_varint(num << 3 | wire)
    if wire == 0:
        return key + enc_varint(val)
    return key + enc_varint(len(val)) + val


def zz(n: int) -> int:
    return (n << 1) ^ (n >> 63) if n < 0 else n << 1


def glyph(gid, w, h, left, top, adv, bitmap=True, rnd=None):
    body = fld(1, 0, gid)
    bm = None
    if bitmap:
        bm = bytes(rnd.randrange(256) for _ in range((w + 6) * (h + 6)))
        body += fld(2, 2, bm)
    body += fld(3, 0, w) + fld(4, 0, h) + fld(5, 0, zz(left)) + fld(6, 0, zz(top)) + fld(7, 0, adv)
    return body, (gid, w, h, left, top, adv, bm)


def make_pbf(name, lo, specs, rnd):
    stack = fld(1, 2, name.encode()) + fld(2, 2, f"{lo}-{lo + 255}".encode())
    truth = []
    for s in specs:
        body, t = glyph(*s, rnd=rnd)
        stack += fld(3, 2, body)
        truth.append(t)
    return fld(1, 2, stack), truth


def expect_fail(fn, *a):
    try:
        fn(*a)
    except Exception:
        return
    raise AssertionError(f"{fn.__name__} accepted malformed input")


def main() -> None:
    rnd = random.Random(7)
    name = "Test Sans Regular"
    specs = [(300, 20, 25, -3, -22, 14), (301, 0, 0, 0, 0, 6, False), (302, 1, 30, 2, -1, 4),
             (400, 40, 40, -12, 5, 30), (511, 5, 5, 0, -26, 8)]
    pbf, truth = make_pbf(name, 256, specs, rnd)
    for payload in (pbf, gzip.compress(pbf)):
        b = B.decode_range_pbf(payload, name, 256, 511)
        got_b = [(g["id"], g["width"], g["height"], g["left"], g["top"], g["advance"], g["bitmap"]) for g in b]
        got_v = V.glyphs_of(payload, name, 256)
        assert got_b == truth, "build decoder mismatch"
        assert got_v == truth, "verify decoder mismatch"
    # Empty range file (no glyphs).
    empty = fld(1, 2, fld(1, 2, name.encode()) + fld(2, 2, b"0-255"))
    assert B.decode_range_pbf(empty, name, 0, 255) == [] and V.glyphs_of(empty, name, 0) == []

    # Merged stack header (fontnik joins the source font names with ", ").
    merged, mtruth = make_pbf(name + ", Test Sans CJK Regular", 256, specs, random.Random(9))
    mb = B.decode_range_pbf(merged, name, 256, 511)
    assert [(g["id"], g["width"], g["height"], g["left"], g["top"], g["advance"], g["bitmap"])
            for g in mb] == mtruth and V.glyphs_of(merged, name, 256) == mtruth

    # Malformed inputs.
    bad_len, _ = make_pbf(name, 256, [(300, 2, 2, 0, 0, 3)], rnd)
    bad_len = bad_len.replace(fld(3, 0, 2) + fld(4, 0, 2), fld(3, 0, 3) + fld(4, 0, 2), 1)
    no_bm, _ = make_pbf(name, 256, [(300, 2, 2, 0, 0, 3, False)], rnd)
    out_of_range, _ = make_pbf(name, 256, [(10, 2, 2, 0, 0, 3)], rnd)
    unordered, _ = make_pbf(name, 256, [(301, 2, 2, 0, 0, 3), (300, 2, 2, 0, 0, 3)], rnd)
    wrong_name, _ = make_pbf("Other", 256, [(300, 2, 2, 0, 0, 3)], rnd)
    prefix_name, _ = make_pbf(name + " Bold", 256, [(300, 2, 2, 0, 0, 3)], rnd)
    for bad in (pbf[:-3], bad_len, no_bm, out_of_range, unordered, wrong_name, prefix_name,
                pbf + pbf):
        expect_fail(B.decode_range_pbf, bad, name, 256, 511)
        expect_fail(V.glyphs_of, bad, name, 256)

    # Synthetic ZIP: deflate + stored members, read by the verify-side reader.
    buf = io.BytesIO()
    members = {"Test Sans Regular/": b"", "Test Sans Regular/256-511.pbf": pbf,
               "Test Sans Regular/0-255.pbf": empty}
    with zipfile.ZipFile(buf, "w") as zf:
        for i, (n, data) in enumerate(members.items()):
            zf.writestr(n, data, compress_type=zipfile.ZIP_DEFLATED if i % 2 else zipfile.ZIP_STORED)
    blob = buf.getvalue()
    entries = V.read_central_directory(blob)
    assert set(entries) == set(members)
    for n, data in members.items():
        assert V.read_member(blob, entries[n]) == data
    print("selftest ok")


if __name__ == "__main__":
    main()
