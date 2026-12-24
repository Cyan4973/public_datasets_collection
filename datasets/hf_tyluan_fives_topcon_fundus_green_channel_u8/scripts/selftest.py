#!/usr/bin/env python3
"""Synthetic self-test for the FIVES recipe decoders (no network, no data).

PNG: random RGB rasters encoded with a reference filter encoder (filter types
0-4 fixed per image and mixed per row, IDAT split into several chunks,
ancillary chunks before/after IDAT) must round-trip through both the build
decoder (fives_png.decode_green) and the verify decoder
(fives_verify.ref_decode_green) to the exact green plane. Malformed inputs
(bad CRC, palette / RGBA / grey / 16-bit / interlaced IHDR, invalid filter
byte, trailing bytes, split IDAT run, unknown critical chunk, truncated zlib)
must be rejected by both.

Parquet: a synthetic file written with a small Thrift compact writer, shaped
like the Hugging Face export (image{bytes,path} optional struct, image_id;
DATA_PAGE v1 PLAIN one-value pages with RLE definition levels; image_id
dictionary-encoded and SNAPPY-compressed; a DATA_PAGE_V2 variant and page
CRCs) must be read back exactly by fives_pq and by the verify PNG locator.

Redaction: synthetic 2048x2048 planes with a 255 glyph inside the top-left
112x64 box must be redacted identically by fives_build.redact_overlay and
fives_verify.ref_redact (box uniform = aperture background, change count
exact, nothing outside the box touched, smaller value on fill ties); a value
> 8 in the strip below the box or in the box's right 8 columns, and a fill
above 4, must be rejected by both.
"""

from __future__ import annotations

import io
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fives_png  # noqa: E402
import fives_pq as pq  # noqa: E402
import fives_verify as fv  # noqa: E402

# ------------------------------------------------------------------ PNG ----


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_row(ft, row, prev, bpp=3):
    out = bytearray(len(row))
    for i, x in enumerate(row):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        pred = [0, a, b, (a + b) // 2, paeth(a, b, c)][ft]
        out[i] = (x - pred) & 255
    return bytes(out)


def chunk(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


def encode_png(pixels, w, h, filters, *, ihdr=None, idat_split=3, pre=(), post=(), filter_override=None):
    stride = 3 * w
    raw = bytearray()
    prev = bytes(stride)
    for y in range(h):
        row = pixels[y * stride : (y + 1) * stride]
        ft = filters[y % len(filters)]
        raw.append(filter_override if (filter_override is not None and y == h // 2) else ft)
        raw += filter_row(ft, row, prev)
        prev = row
    z = zlib.compress(bytes(raw), 9)
    parts = [z[i * len(z) // idat_split : (i + 1) * len(z) // idat_split] for i in range(idat_split)]
    body = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr or struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    for t, d in pre:
        body += chunk(t, d)
    for p in parts:
        body += chunk(b"IDAT", p)
    for t, d in post:
        body += chunk(t, d)
    return body + chunk(b"IEND", b"")


def rand_pixels(rng, w, h, smooth):
    if not smooth:
        return bytes(rng.randrange(256) for _ in range(3 * w * h))
    out = bytearray(3 * w * h)
    for y in range(h):
        for x in range(w):
            for c in range(3):
                out[(y * w + x) * 3 + c] = (x * (c + 1) + y * 3 + rng.randrange(4)) & 255
    return bytes(out)


def both_decoders(png, w, h):
    g1, info = fives_png.decode_green(png, w, h)
    g2 = fv.ref_decode_green(png, w, h)
    return g1, g2, info


def test_png():
    rng = random.Random(20261224)
    n = 0
    plans = [[0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 2, 4]]
    for w, h in ((37, 23), (64, 5), (1, 7), (5, 1), (129, 17)):
        for smooth in (False, True):
            px = rand_pixels(rng, w, h, smooth)
            green = px[1::3]
            for plan in plans:
                for split, pre, post in ((1, (), ()), (4, ((b"pHYs", b"\x00" * 9),), ((b"tEXt", b"k\x00v"),))):
                    png = encode_png(px, w, h, plan, idat_split=split, pre=pre, post=post)
                    g1, g2, info = both_decoders(png, w, h)
                    if g1 != green or g2 != green:
                        raise SystemExit(f"FAIL: PNG round trip {w}x{h} smooth={smooth} plan={plan} split={split}")
                    if sum(info["filter_rows"]) != h or info["idat_chunks"] != split:
                        raise SystemExit("FAIL: filter/IDAT accounting")
                    n += 1
    # a full-size image through the build decoder (speed + size path)
    w = h = 2048
    px = bytes((x * 7 + (x // 3) * 5) & 255 for x in range(3 * w)) * h
    png = encode_png(px, w, h, [4, 1, 2, 3, 0], idat_split=8)
    g1, _info = fives_png.decode_green(png)
    if g1 != px[1::3]:
        raise SystemExit("FAIL: full-size round trip")
    n += 1

    w, h = 19, 11
    px = rand_pixels(rng, w, h, False)
    good = encode_png(px, w, h, [0, 1, 2, 3, 4])
    bad = []
    b = bytearray(good)
    b[40] ^= 1
    bad.append(("crc", bytes(b)))
    for name, ih in (
        ("palette", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0)),
        ("rgba", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)),
        ("grey", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)),
        ("rgb16", struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, 0)),
        ("interlaced", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 1)),
        ("wrong_size", struct.pack(">IIBBBBB", w + 1, h, 8, 2, 0, 0, 0)),
    ):
        bad.append((name, encode_png(px, w, h, [0], ihdr=ih)))
    bad.append(("filter5", encode_png(px, w, h, [0], filter_override=5)))
    bad.append(("trailing", good + b"\x00"))
    bad.append(("split_idat", encode_png(px, w, h, [1], idat_split=1, pre=(), post=()).replace(b"IEND", b"IEND")))
    # IDAT run interrupted by an ancillary chunk
    z = zlib.compress(b"".join(b"\x00" + px[y * 3 * w : (y + 1) * 3 * w] for y in range(h)))
    ih = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    bad[-1] = ("split_idat", b"\x89PNG\r\n\x1a\n" + ih + chunk(b"IDAT", z[:10]) + chunk(b"tEXt", b"a\x00b") + chunk(b"IDAT", z[10:]) + chunk(b"IEND", b""))
    bad.append(("critical", b"\x89PNG\r\n\x1a\n" + ih + chunk(b"ABCD", b"") + chunk(b"IDAT", z) + chunk(b"IEND", b"")))
    bad.append(("truncated_zlib", b"\x89PNG\r\n\x1a\n" + ih + chunk(b"IDAT", z[:-6]) + chunk(b"IEND", b"")))
    for name, png in bad:
        for label, fn in (("build", lambda p: fives_png.decode_green(p, w, h)), ("verify", lambda p: fv.ref_decode_green(p, w, h))):
            try:
                fn(png)
            except (fives_png.DecodeError, fv.VerifyError, zlib.error, struct.error):
                continue
            raise SystemExit(f"FAIL: {label} decoder accepted malformed PNG ({name})")
    print(f"selftest png_roundtrips={n} malformed_rejected={len(bad)}x2")


# -------------------------------------------------------------- parquet ----


def uvarint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n):
    return (n << 1) ^ (n >> 63)


class TW:
    """Tiny Thrift compact writer: fields as (id, type, value)."""

    @staticmethod
    def struct(fields):
        out = bytearray()
        last = 0
        for fid, t, v in fields:
            delta = fid - last
            if t in ("T", "F"):
                ct = 1 if v else 2
                out.append((delta << 4) | ct)
                last = fid
                continue
            ct = {"i32": 5, "i64": 6, "bin": 8, "list": 9, "struct": 12}[t]
            out.append((delta << 4) | ct if 0 < delta <= 15 else ct)
            if not 0 < delta <= 15:
                out += uvarint(zz(fid))
            last = fid
            if t in ("i32", "i64"):
                out += uvarint(zz(v))
            elif t == "bin":
                out += uvarint(len(v)) + v
            elif t == "struct":
                out += v
            elif t == "list":
                et, items = v
                ect = {"i32": 5, "bin": 8, "struct": 12}[et]
                out.append((len(items) << 4) | ect if len(items) < 15 else 0xF0 | ect)
                if len(items) >= 15:
                    out += uvarint(len(items))
                for it in items:
                    if et == "i32":
                        out += uvarint(zz(it))
                    elif et == "bin":
                        out += uvarint(len(it)) + it
                    else:
                        out += it
        out.append(0)
        return bytes(out)


def snappy_literal(data):
    out = bytearray(uvarint(len(data)))
    pos = 0
    while pos < len(data):
        piece = data[pos : pos + 60]
        out.append((len(piece) - 1) << 2)
        out += piece
        pos += len(piece)
    return bytes(out)


def rle_levels(levels, bw):
    out = bytearray()
    i = 0
    while i < len(levels):
        j = i
        while j < len(levels) and levels[j] == levels[i]:
            j += 1
        out += uvarint((j - i) << 1) + bytes([levels[i]])[: (bw + 7) // 8]
        i = j
    return bytes(out)


def plain(vals):
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def page(ptype, unc, comp_payload, sub_id, sub, crc=False):
    fields = [(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(comp_payload))]
    if crc:
        c = zlib.crc32(comp_payload) & 0xFFFFFFFF
        fields.append((4, "i32", c - (1 << 32) if c >= 1 << 31 else c))
    fields.append((sub_id, "struct", sub))
    return TW.struct(fields) + comp_payload


def v1_data_page(vals, max_def, codec, enc=0, crc=False, dict_idx=None):
    levels = [max_def if v is not None else 0 for v in vals]
    bw = max_def.bit_length()
    lv = rle_levels(levels, bw)
    body = struct.pack("<I", len(lv)) + lv
    if dict_idx is None:
        body += plain([v for v in vals if v is not None])
    else:
        body += bytes([8]) + rle_levels(dict_idx, 8)
    comp = snappy_literal(body) if codec == 1 else body
    sub = TW.struct([(1, "i32", len(vals)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])
    return page(0, len(body), comp, 5, sub, crc)


def v2_data_page(vals, max_def, codec):
    levels = [max_def if v is not None else 0 for v in vals]
    lv = rle_levels(levels, max_def.bit_length())
    values = plain([v for v in vals if v is not None])
    comp = snappy_literal(values) if codec == 1 else values
    sub = TW.struct(
        [(1, "i32", len(vals)), (2, "i32", levels.count(0)), (3, "i32", len(vals)), (4, "i32", 0), (5, "i32", len(lv)), (6, "i32", 0)]
    )
    return page(3, len(lv) + len(values), lv + comp, 8, sub)


def build_parquet(pngs, ids, paths, *, v2=False, crc=False):
    buf = bytearray(b"PAR1")
    cols = []

    def colmeta(path, codec, encs, start, length, nvals, dict_off=None):
        f = [
            (1, "i32", 6),
            (2, "list", ("i32", encs)),
            (3, "list", ("bin", [p.encode() for p in path.split(".")])),
            (4, "i32", codec),
            (5, "i64", nvals),
            (6, "i64", length),
            (7, "i64", length),
            (9, "i64", start if dict_off is None else start + 0),
        ]
        if dict_off is not None:
            f[-1] = (9, "i64", start + dict_off)
            f.append((11, "i64", start))
        return TW.struct([(2, "i64", start), (3, "struct", TW.struct(f))])

    # image.bytes: one value per page
    start = len(buf)
    for p in pngs:
        buf += v2_data_page([p], 2, 0) if v2 else v1_data_page([p], 2, 0, crc=crc)
    cols.append(colmeta("image.bytes", 0, [3, 0], start, len(buf) - start, len(pngs)))
    # image.path: all in one page (nullable)
    start = len(buf)
    buf += v1_data_page(paths, 2, 0, crc=crc)
    cols.append(colmeta("image.path", 0, [3, 0], start, len(buf) - start, len(paths)))
    # mask.bytes / mask.path: tiny placeholder pages
    for name in ("mask.bytes", "mask.path"):
        start = len(buf)
        buf += v1_data_page([b"m"] * len(pngs), 2, 0)
        cols.append(colmeta(name, 0, [3, 0], start, len(buf) - start, len(pngs)))
    # image_id: snappy dictionary page + RLE_DICTIONARY data page
    start = len(buf)
    uniq = sorted(set(ids))
    dbody = plain(uniq)
    dpage = page(2, len(dbody), snappy_literal(dbody), 7, TW.struct([(1, "i32", len(uniq)), (2, "i32", 0)]), crc)
    buf += dpage
    buf += v1_data_page(ids, 1, 1, enc=8, crc=crc, dict_idx=[uniq.index(i) for i in ids])
    cols.append(colmeta("image_id", 1, [0, 3, 8], start, len(buf) - start, len(ids), dict_off=len(dpage)))

    schema = [
        TW.struct([(3, "i32", 0), (4, "bin", b"schema"), (5, "i32", 3)]),
        TW.struct([(3, "i32", 1), (4, "bin", b"image"), (5, "i32", 2)]),
        TW.struct([(1, "i32", 6), (3, "i32", 1), (4, "bin", b"bytes")]),
        TW.struct([(1, "i32", 6), (3, "i32", 1), (4, "bin", b"path")]),
        TW.struct([(3, "i32", 1), (4, "bin", b"mask"), (5, "i32", 2)]),
        TW.struct([(1, "i32", 6), (3, "i32", 1), (4, "bin", b"bytes")]),
        TW.struct([(1, "i32", 6), (3, "i32", 1), (4, "bin", b"path")]),
        TW.struct([(1, "i32", 6), (3, "i32", 1), (4, "bin", b"image_id")]),
    ]
    rg = TW.struct([(1, "list", ("struct", cols)), (2, "i64", len(buf)), (3, "i64", len(pngs))])
    meta = TW.struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", len(pngs)), (4, "list", ("struct", [rg]))])
    buf += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(buf)


def test_parquet():
    rng = random.Random(7)
    w, h = 13, 9
    pngs = [encode_png(rand_pixels(rng, w, h, k % 2 == 1), w, h, [k % 5, 4]) for k in range(17)]
    ids = [f"{k + 1}_{'ADGN'[k % 4]}" for k in range(17)]
    paths = [None if k % 3 == 0 else f"{ids[k]}.png".encode() for k in range(17)]
    cases = 0
    for v2 in (False, True):
        for crc in (False, True):
            if v2 and crc:
                continue
            data = build_parquet(pngs, [i.encode() for i in ids], paths, v2=v2, crc=crc)
            fh = io.BytesIO(data)
            meta = pq.read_metadata(fh, len(data))
            leaves = pq.schema_leaves(meta)
            if {k: v["max_def"] for k, v in leaves.items()} != {"image.bytes": 2, "image.path": 2, "mask.bytes": 2, "mask.path": 2, "image_id": 1}:
                raise SystemExit("FAIL: synthetic schema levels")
            g = pq.row_groups(meta)[0]
            stats: dict = {}
            got = list(pq.iter_byte_array_column(fh, g["columns"]["image.bytes"], leaves["image.bytes"], stats))
            got_ids = [v.decode() for v in pq.iter_byte_array_column(fh, g["columns"]["image_id"], leaves["image_id"])]
            got_paths = list(pq.iter_byte_array_column(fh, g["columns"]["image.path"], leaves["image.path"]))
            if got != pngs or got_ids != ids or got_paths != paths:
                raise SystemExit(f"FAIL: synthetic parquet read-back v2={v2} crc={crc}")
            if crc and stats.get("crc_checked") != len(pngs):
                raise SystemExit("FAIL: page CRCs not checked")
            col = g["columns"]["image.bytes"]
            located = fv.locate_pngs(data[col["data_page_offset"] : col["data_page_offset"] + col["compressed"]], len(pngs))
            if located != pngs:
                raise SystemExit("FAIL: verify PNG locator")
            for p in got:
                g1, _ = fives_png.decode_green(p, w, h)
                if g1 != fv.ref_decode_green(p, w, h):
                    raise SystemExit("FAIL: decoders disagree on parquet PNG")
            cases += 1
    # corrupted page CRC must be rejected
    data = bytearray(build_parquet(pngs, [i.encode() for i in ids], paths, crc=True))
    fh = io.BytesIO(bytes(data))
    meta = pq.read_metadata(fh, len(data))
    col = pq.row_groups(meta)[0]["columns"]["image.bytes"]
    first_sig = data.find(b"\x89PNG", col["data_page_offset"])
    data[first_sig + 20] ^= 0xFF
    fh = io.BytesIO(bytes(data))
    try:
        list(pq.iter_byte_array_column(fh, col, pq.schema_leaves(meta)["image.bytes"]))
    except pq.ParquetError:
        pass
    else:
        raise SystemExit("FAIL: corrupted page CRC accepted")
    # unsupported codec must be rejected
    try:
        pq._decompress(6, b"x", 1)
    except pq.ParquetError:
        pass
    else:
        raise SystemExit("FAIL: ZSTD codec accepted")
    print(f"selftest parquet_cases={cases} crc_rejection=ok codec_rejection=ok")


# ------------------------------------------------------------ redaction ----


def synth_plane(bg=0, glyph=True, rng=None):
    """2048x2048 plane: dark aperture corner (bg, with 1s sprinkled), a 255
    glyph inside the box, and a bright retinal disc far from the corner."""
    rng = rng or random.Random(3)
    w = h = 2048
    p = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            if (x - 1024) ** 2 + (y - 1024) ** 2 < 900 ** 2:
                p[y * w + x] = 40 + (x * 3 + y * 5 + rng.randrange(7)) % 200
    for y in range(0, 200):
        for x in range(0, 120):
            if p[y * w + x] == 0:
                p[y * w + x] = bg if rng.randrange(5) else bg + 1
    if glyph:
        for y in range(10, 106):
            for x in range(4, 53):
                if (x + y) % 3 == 0 or y in (30, 31, 70):
                    p[y * w + x] = 255
    return bytes(p)


def test_redaction():
    import fives_build as fb  # noqa: E402

    w = 2048
    cases = 0
    for bg, glyph in ((0, True), (3, True), (0, False)):
        plane = synth_plane(bg, glyph)
        before = [plane[y * w + x] for y in range(112) for x in range(64)]
        a = fb.redact_overlay(plane)
        b = fv.ref_redact(plane)
        if a != b:
            raise SystemExit(f"FAIL: build/verify redaction disagree bg={bg} glyph={glyph}")
        out, fill, changed = a
        if fill != bg or changed != sum(1 for v in before if v != fill):
            raise SystemExit(f"FAIL: redaction fill/changed bg={bg}: {fill}/{changed}")
        if glyph and changed < 1000:
            raise SystemExit("FAIL: glyph not counted")
        if fv.box_uniform_value(out) != fill or max(out[y * w : y * w + 64] for y in range(112)) != bytes([fill]) * 64:
            raise SystemExit("FAIL: box not uniform after redaction")
        if out[112 * w :] != plane[112 * w :] or any(
            out[y * w + 64 : (y + 1) * w] != plane[y * w + 64 : (y + 1) * w] for y in range(112)
        ):
            raise SystemExit("FAIL: redaction touched pixels outside the box")
        cases += 1
    # tie on the fill histogram -> smaller value
    p = bytearray(synth_plane(0, True))
    for i, y in enumerate(range(112, 176)):
        for x in range(64):
            p[y * w + x] = 2 if (x + i) % 2 else 1
    if fb.redact_overlay(bytes(p))[1] != 1 or fv.ref_redact(bytes(p))[1] != 1:
        raise SystemExit("FAIL: fill tie-break")
    cases += 1
    # guard failures: value > 8 in the strip below the box, in the right edge
    # columns of the box, and a fill above 4
    rejects = 0
    base = synth_plane(0, True)
    for label, y, x, v in (("below", 150, 10, 9), ("edge", 50, 60, 255), ("fill", None, None, 5)):
        p = bytearray(base)
        if y is None:
            for yy in range(112, 176):
                p[yy * w : yy * w + 64] = bytes([v]) * 64
        else:
            p[y * w + x] = v
        for name, fn, err in (("build", fb.redact_overlay, fb.BuildError), ("verify", fv.ref_redact, fv.VerifyError)):
            try:
                fn(bytes(p))
            except err:
                rejects += 1
                continue
            raise SystemExit(f"FAIL: {name} redaction accepted guard violation ({label})")
    # a glyph pixel inside the box but left of the edge columns must NOT trip the guard
    p = bytearray(base)
    p[111 * w + 55] = 255
    fb.redact_overlay(bytes(p))
    fv.ref_redact(bytes(p))
    print(f"selftest redaction_cases={cases} guard_rejections={rejects}")


if __name__ == "__main__":
    test_png()
    test_parquet()
    test_redaction()
    print("selftest ok")
