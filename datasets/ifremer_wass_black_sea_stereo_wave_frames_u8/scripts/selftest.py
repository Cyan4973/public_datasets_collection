#!/usr/bin/env python3
"""Synthetic self-test of both TIFF decoders (wass_tiff.py and verify_frames.py).

1. Small 7x11 image, RowsPerStrip 3 (short last strip), strips written in
   reverse order with gaps and the IFD before the pixel data: both decoders
   must return the expected row-major array.
2. Full-size replicas of the two pinned campaign layouts (pixels contiguous
   from offset 8, IFD at the tail, the exact tag set and trailing arrays):
   decode_frame must accept them and reproduce the exact pinned file sizes.
3. Negative cases: compression 5, 16-bit, RGB, wrong campaign size, degenerate
   (constant / mostly one value) frames must be rejected.
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_frames  # noqa: E402
import wass_tiff as wt  # noqa: E402


def write_tiff(pixels: bytes, w: int, h: int, rps: int, software: str, *, shuffled: bool = False,
               overrides: dict | None = None) -> bytes:
    nstrips = (h + rps - 1) // rps
    strips = [pixels[s * rps * w: min((s + 1) * rps, h) * w] for s in range(nstrips)]
    sw = software.encode("latin-1") + b"\x00"
    ntags = 15
    ifd_size = 2 + 12 * ntags + 4
    arrays_size = 4 * nstrips * 2 + 16 + len(sw)
    if shuffled:
        ifd_off = 8
        data_start = ifd_off + ifd_size + arrays_size + 5
        arr_off = ifd_off + ifd_size
    else:
        data_start = 8
        ifd_off = 8 + len(pixels)
        arr_off = ifd_off + ifd_size
    offsets = [0] * nstrips
    body = {}
    pos = data_start
    order = list(reversed(range(nstrips))) if shuffled else list(range(nstrips))
    for s in order:
        offsets[s] = pos
        body[pos] = strips[s]
        pos += len(strips[s]) + (3 if shuffled else 0)
    so_off = arr_off
    sc_off = so_off + 4 * nstrips
    xr_off = sc_off + 4 * nstrips
    yr_off = xr_off + 8
    sw_off = yr_off + 8
    entries = {
        256: (3, 1, w), 257: (3, 1, h), 258: (3, 1, 8), 259: (3, 1, 1), 262: (3, 1, 1), 266: (3, 1, 1),
        273: (4, nstrips, so_off), 277: (3, 1, 1), 278: (3, 1, rps), 279: (4, nstrips, sc_off),
        282: (5, 1, xr_off), 283: (5, 1, yr_off), 284: (3, 1, 1), 296: (3, 1, 2), 305: (2, len(sw), sw_off),
    }
    for tag, val in (overrides or {}).items():
        entries[tag] = val
    total = max(pos, sw_off + len(sw))
    buf = bytearray(total)
    buf[0:8] = b"II*\x00" + struct.pack("<I", ifd_off)
    struct.pack_into("<H", buf, ifd_off, ntags)
    for i, tag in enumerate(sorted(entries)):
        typ, cnt, val = entries[tag]
        if typ == 3 and cnt == 1:
            struct.pack_into("<HHIHH", buf, ifd_off + 2 + 12 * i, tag, typ, cnt, val, 0)
        else:
            struct.pack_into("<HHII", buf, ifd_off + 2 + 12 * i, tag, typ, cnt, val)
    struct.pack_into("<I", buf, ifd_off + 2 + 12 * ntags, 0)
    struct.pack_into("<%dI" % nstrips, buf, so_off, *offsets)
    struct.pack_into("<%dI" % nstrips, buf, sc_off, *[len(s) for s in strips])
    struct.pack_into("<II", buf, xr_off, 419430400, 2097152)
    struct.pack_into("<II", buf, yr_off, 419430400, 2097152)
    buf[sw_off: sw_off + len(sw)] = sw
    for p, data in body.items():
        buf[p: p + len(data)] = data
    return bytes(buf)


def expect_error(fn, label):
    try:
        fn()
    except (wt.TiffError, SystemExit, KeyError, IndexError, struct.error):
        return
    raise AssertionError(f"{label}: expected rejection")


def main():
    w, h, rps = 7, 11, 3
    pixels = bytes((r * 31 + c * 7 + 3) % 256 for r in range(h) for c in range(w))
    small = write_tiff(pixels, w, h, rps, "selftest", shuffled=True)
    got, info = wt.decode_pixels(small, w, h)
    assert got == pixels, "wass_tiff strip concat mismatch"
    assert info["strips"] == 4 and info["rows_per_strip"] == 3
    assert small[8:8 + w * h] != pixels, "shuffled layout must not be contiguous at offset 8"
    assert verify_frames.rebuild(small, w, h) == pixels, "verify row rebuild mismatch"

    for name, val in ((259, (3, 1, 5)), (258, (3, 1, 16)), (262, (3, 1, 2)), (277, (3, 1, 3))):
        bad = write_tiff(pixels, w, h, rps, "selftest", shuffled=True, overrides={name: val})
        expect_error(lambda: wt.decode_pixels(bad, w, h), f"tag {name}")

    # Full-size replicas of the pinned campaign layouts.
    W, H = wt.WIDTH, wt.HEIGHT
    row = bytes(range(256)) * (W // 256 + 1)
    big = b"".join(row[r % 97: r % 97 + W] for r in range(H))
    for campaign, lay in wt.LAYOUTS.items():
        buf = write_tiff(big, W, H, lay["rows_per_strip"], lay["software"])
        assert len(buf) == lay["size"], f"{campaign}: replica size {len(buf)} != {lay['size']}"
        assert wt.decode_frame(buf, campaign) == big
        assert verify_frames.rebuild(buf) == big
        other = "BS_2013" if campaign == "BS_2011" else "BS_2011"
        expect_error(lambda: wt.decode_frame(buf, other), f"{campaign} as {other}")
        st = wt.frame_stats(big)
        assert not wt.degeneracy_problem(st), st

    # Degeneracy rule.
    assert wt.degeneracy_problem(wt.frame_stats(bytes(1000)))
    mostly = bytes([255]) * 850 + bytes(range(150))
    assert wt.degeneracy_problem(wt.frame_stats(mostly))
    narrow = bytes(40 + (i % 20) for i in range(1000))
    assert wt.degeneracy_problem(wt.frame_stats(narrow))
    print("selftest ok")


if __name__ == "__main__":
    main()
