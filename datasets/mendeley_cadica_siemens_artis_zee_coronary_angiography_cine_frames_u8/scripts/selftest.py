#!/usr/bin/env python3
"""Self-test of both PNG decoders, both zip readers and both selection rules
on synthetic inputs (no downloads needed). Run first by build.sh and verify.sh.
"""
from __future__ import annotations

import os
import random
import struct
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadica_build as A  # noqa: E402
import cadica_pins as P  # noqa: E402
import cadica_verify as B  # noqa: E402
from cadica_png import decode_gray8  # noqa: E402


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def chunk(ctype: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", zlib.crc32(ctype + body))


def encode_png(px, w, h, filters, idat_parts=1, extra=(), ihdr=None, zcut=0, tail=b""):
    raw = bytearray()
    prev = bytes(w)
    for y in range(h):
        row = px[y * w:(y + 1) * w]
        f = filters[y % len(filters)]
        raw.append(f)
        for x in range(w):
            a = row[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            pred = (0, a, b, (a + b) // 2, paeth(a, b, c), 0)[f]
            raw.append((row[x] - pred) & 255)
        prev = row
    z = zlib.compress(bytes(raw), 6)
    if zcut:
        z = z[:-zcut]
    ihdr = ihdr or struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    for c in extra:
        out += c
    step = max(1, -(-len(z) // idat_parts))
    for i in range(0, len(z), step):
        out += chunk(b"IDAT", z[i:i + step])
    return out + chunk(b"IEND", b"") + tail


def synth_image(rng, w, h):
    # smooth gradient + vessel-like dark band + noise + black border
    px = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            v = 90 + (x * 70) // max(1, w) + (y * 40) // max(1, h) + rng.randint(-25, 25)
            if abs(x - y - w // 4) < max(1, w // 16):
                v -= 60
            if x < w // 10 or y >= h - h // 12:
                v = 0
            px[y * w + x] = max(0, min(255, v))
    return bytes(px)


def both_decode(data, w, h):
    a = decode_gray8(data, w, h)
    b = bytes(B.png_decode_b(data, w, h))
    return a, b


def test_png():
    rng = random.Random(1234)
    n = 0
    for (w, h) in ((1, 1), (2, 3), (7, 5), (33, 17), (64, 9)):
        for mode in range(7):
            px = bytes(rng.randrange(256) for _ in range(w * h)) if mode % 2 else synth_image(rng, w, h)
            filters = [mode] if mode < 5 else [rng.randrange(5) for _ in range(h)]
            data = encode_png(px, w, h, filters, idat_parts=1 + mode % 3,
                              extra=[chunk(b"tEXt", b"Software\x00test")] if mode == 6 else ())
            a, b = both_decode(data, w, h)
            assert a == px and b == px, (w, h, mode)
            n += 1
    w = h = 512
    px = synth_image(rng, w, h)
    for filters in ([4], [3], [2], [1], [0], [4, 3, 2, 1, 0, 4, 4, 3]):
        data = encode_png(px, w, h, filters, idat_parts=3)
        a, b = both_decode(data, w, h)
        assert a == px and b == px, filters
        n += 1
    # malformed inputs must be rejected by both decoders
    w, h = 9, 6
    px = synth_image(rng, w, h)
    good = encode_png(px, w, h, [4])
    bad = {
        "signature": b"\x89PNG\r\n\x1a\x00" + good[8:],
        "crc": good[:20] + bytes([good[20] ^ 1]) + good[21:],
        "bitdepth16": encode_png(px, w, h, [0], ihdr=struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0)),
        "rgb": encode_png(px, w, h, [0], ihdr=struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)),
        "interlace": encode_png(px, w, h, [0], ihdr=struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 1)),
        "width": encode_png(px, w, h, [0], ihdr=struct.pack(">IIBBBBB", w + 1, h, 8, 0, 0, 0, 0)),
        "filter5": encode_png(px, w, h, [5]),
        "zlib_truncated": encode_png(px, w, h, [1], zcut=3),
        "after_iend": encode_png(px, w, h, [1], tail=b"x"),
        "plte": encode_png(px, w, h, [1], extra=[chunk(b"PLTE", b"\x00\x00\x00")]),
        "critical": encode_png(px, w, h, [1], extra=[chunk(b"ABCD", b"")]),
        "no_iend": good[:-12],
    }
    for label, data in bad.items():
        for dec, exc in ((decode_gray8, ValueError), (B.png_decode_b, B.VerifyError)):
            try:
                dec(data, w, h)
            except exc:
                continue
            raise AssertionError(f"{dec.__name__} accepted malformed PNG ({label})")
    return n, len(bad)


def infozip_like(members):
    """Minimal Info-ZIP-style writer: dirs stored (flag 0), files deflated with a
    signed data descriptor (flag 8), then central directory and EOCD."""
    out = bytearray()
    cd = bytearray()
    for name, data in members:
        nb = name.encode()
        off = len(out)
        if name.endswith("/"):
            out += struct.pack("<4s5H3L2H", b"PK\x03\x04", 10, 0, 0, 0, 0, 0, 0, 0, len(nb), 0) + nb
            crc = csz = usz = 0
            flags, meth = 0, 0
        else:
            co = zlib.compressobj(6, zlib.DEFLATED, -15)
            comp = co.compress(data) + co.flush()
            crc, csz, usz = zlib.crc32(data), len(comp), len(data)
            flags, meth = 8, 8
            out += struct.pack("<4s5H3L2H", b"PK\x03\x04", 20, 8, 8, 0, 0, 0, 0, 0, len(nb), 0) + nb
            out += comp + struct.pack("<4s3L", b"PK\x07\x08", crc, csz, usz)
        cd += struct.pack("<4s6H3L5H2L", b"PK\x01\x02", 20, 20, flags, meth, 0, 0, crc, csz, usz,
                          len(nb), 0, 0, 0, 0, 0x10 if name.endswith("/") else 0, off) + nb
    cd_off = len(out)
    n = len(members)
    out += cd + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, n, n, len(cd), cd_off, 0)
    return bytes(out)


def synth_archive(rng, layout):
    """layout: list of (folder, p, v, frame_numbers). Returns (members, frames)."""
    members = [("CADICA/", b""), ("CADICA/metadata.xlsx", os.urandom(300))]
    frames = {}
    for folder, p, v, fnos in layout:
        base = f"CADICA/{folder}/p{p}/v{v}/"
        members.append((base, b""))
        members.append((base + "input/", b""))
        for fno in fnos:
            px = synth_image(rng, 512, 512)
            data = encode_png(px, 512, 512, [rng.randrange(5) for _ in range(512)], idat_parts=2)
            members.append((base + f"input/p{p}_v{v}_{fno:05d}.png", data))
            frames[(p, v, fno)] = px
        members.append((base + f"p{p}_v{v}_selectedFrames.txt", b"p_v_00001\n"))
        members.append((base + ".DS_Store", b"\x00" * 16))
    members.append(("CADICA/selectedVideos/CADICAprojections.json", b"{}"))
    return members, frames


def test_archive(tmp):
    rng = random.Random(99)
    layout = [("nonselectedVideos", 1, 15, [1, 2]), ("selectedVideos", 1, 3, [1]),
              ("nonselectedVideos", 2, 1, [1, 2, 3]), ("selectedVideos", 10, 2, [2, 1, 3]),
              ("selectedVideos", 2, 7, [1, 3]), ("nonselectedVideos", 3, 4, [1])]
    members, frames = synth_archive(rng, layout)
    inner = infozip_like(members)
    outer_path = os.path.join(tmp, "outer.zip")
    with zipfile.ZipFile(outer_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("X/CADICA.zip", inner)
    n_sel = 4
    # Reader A: nested zipfile over the streamed outer member
    with zipfile.ZipFile(outer_path) as outer, outer.open("X/CADICA.zip") as st:
        izf = zipfile.ZipFile(st)
        videos, counters = A.list_videos(izf.infolist())
        sel_a = A.select_keys(videos.keys(), n_sel)
        wanted = sorted((zi.header_offset, k, f, zi) for k in sel_a for f, zi in videos[k]["frames"].items())
        got_a = {(k[0], k[1], f): izf.read(zi) for _o, k, f, zi in wanted}
    assert counters["hidden_skipped"] == len(layout), counters
    # Reader B: manual outer parse + streaming local-header walker
    entries, kept, sums = B.walk_inner(B.outer_member_chunks(outer_path, pinned=False),
                                       lambda name: name.endswith(".png"))
    assert [n for _o, n in entries] == [m[0] for m in members]
    vids = B.derive_videos([n for _o, n in entries])
    sel_b = B.evenly_spaced(vids.keys(), n_sel)
    assert sel_a == sel_b, (sel_a, sel_b)
    expected = [sorted(k for k in {(p, v) for _f, p, v, _n in layout})[(2 * i + 1) * 6 // 8] for i in range(4)]
    assert sel_a == expected, (sel_a, expected)
    for (p, v, f), data in got_a.items():
        assert kept[vids[(p, v)][1][f]] == data
    # decode_video (A) then check_video (B) on one multi-frame video with
    # frames stored out of order (p10/v2: 2,1,3)
    key = (10, 2)
    order = sorted(videos[key]["frames"])
    pngs = [izf_bytes for izf_bytes in (kept[vids[key][1][f]] for f in order)]
    out = os.path.join(tmp, "p10_v2.bin")
    ra = A.decode_video((key, "selectedVideos", order, pngs, out))
    with open(out, "rb") as fh:
        blob = fh.read()
    assert blob == b"".join(frames[(10, 2, f)] for f in (1, 2, 3))
    rb = B.check_video((key, order, pngs, out))
    for k in ("sha256", "min", "max", "distinct_values", "zero_fraction", "modal_fraction", "used_code_mask",
              "max_frame_code_gap_runs", "frames_using_code_255"):
        assert ra[k] == rb[k], (k, ra[k], rb[k])
    # regime metrics of A and B agree on crafted frames with known gap runs
    for codes, runs, top in (([5, 6, 7, 200], 1, 0), ([0, 2, 4, 255], 3, 1), (list(range(30, 220)), 0, 0),
                             ([1, 3, 3, 9, 10, 12, 254], 4, 0)):
        px = bytes(codes[i % len(codes)] for i in range(512 * 512))
        png = encode_png(px, 512, 512, [i % 5 for i in range(512)])
        f2 = os.path.join(tmp, "regime.bin")
        ra2 = A.decode_video(((1, 1), "selectedVideos", [1, 2], [png, png], f2))
        rb2 = B.check_video(((1, 1), [1, 2], [png, png], f2))
        assert (ra2["max_frame_code_gap_runs"], ra2["frames_using_code_255"]) == (runs, 2 * top), (codes, ra2)
        assert (rb2["max_frame_code_gap_runs"], rb2["frames_using_code_255"]) == (runs, 2 * top), (codes, rb2)
    # a video present in both folders is fatal for both readers
    dup_names = ["CADICA/selectedVideos/p5/v1/input/p5_v1_00001.png",
                 "CADICA/nonselectedVideos/p5/v1/input/p5_v1_00002.png"]
    try:
        B.derive_videos(dup_names)
        raise AssertionError("B accepted a duplicated video")
    except B.VerifyError:
        pass

    class ZI:
        def __init__(self, n):
            self.filename = n

        def is_dir(self):
            return False
    try:
        A.list_videos([ZI(n) for n in dup_names])
        raise AssertionError("A accepted a duplicated video")
    except SystemExit:
        pass
    # pinned stray handling: a matching stray + twin is dropped, a changed
    # stray or missing twin is fatal, an unpinned misplaced frame stays fatal
    stray = "CADICA/selectedVideos/p1/v3/input/p2_v7_00001.png"
    twin = vids[(2, 7)][1][1]
    tcrc, tsize = sums[twin]
    pins = {stray: (tcrc, tsize, twin)}
    names_b = [n for _o, n in entries] + [stray]
    sums_b = dict(sums)
    sums_b[stray] = (tcrc, tsize)
    assert B.remove_strays(names_b, sums_b, pins) == [n for _o, n in entries]
    for bad_pins in ({stray: (tcrc ^ 1, tsize, twin)}, {stray: (tcrc, tsize, twin + "x")}):
        try:
            B.remove_strays(names_b, sums_b, bad_pins)
            raise AssertionError("B accepted a changed stray pin")
        except B.VerifyError:
            pass
    try:
        B.derive_videos(names_b)
        raise AssertionError("B accepted an unpinned misplaced frame")
    except B.VerifyError:
        pass

    class SZ:
        def __init__(self, n, crc, size):
            self.filename, self.CRC, self.file_size = n, crc, size

        def is_dir(self):
            return False
    infos_a = [SZ(twin, tcrc, tsize), SZ(stray, tcrc, tsize)]
    assert [z.filename for z in A.drop_known_strays(infos_a, pins)] == [twin]
    try:
        A.drop_known_strays([SZ(twin, tcrc, tsize), SZ(stray, tcrc, tsize + 1)], pins)
        raise AssertionError("A accepted a changed stray pin")
    except SystemExit:
        pass
    try:
        A.list_videos(infos_a)
        raise AssertionError("A accepted an unpinned misplaced frame")
    except SystemExit:
        pass
    # corrupted inner member CRC is fatal for reader B
    bad_inner = bytearray(inner)
    i = bad_inner.find(b"PK\x07\x08")
    bad_inner[i + 4] ^= 0xFF
    bad_path = os.path.join(tmp, "bad.zip")
    with zipfile.ZipFile(bad_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("X/CADICA.zip", bytes(bad_inner))
    try:
        B.walk_inner(B.outer_member_chunks(bad_path, pinned=False), lambda n: False)
        raise AssertionError("B accepted a CRC mismatch")
    except B.VerifyError:
        pass
    return len(members)


def main():
    assert P.FRAME_WIDTH == 512 and P.FRAME_HEIGHT == 512
    n_png, n_bad = test_png()
    with tempfile.TemporaryDirectory(prefix="cadica_selftest_") as tmp:
        n_members = test_archive(tmp)
    print(f"selftest ok: {n_png} PNG round trips through decoders A and B, {n_bad} malformed PNGs rejected, "
          f"synthetic {n_members}-member Info-ZIP-style nested archive read identically by readers A and B")


if __name__ == "__main__":
    main()
