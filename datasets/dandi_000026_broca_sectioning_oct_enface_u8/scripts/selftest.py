#!/usr/bin/env python3
"""Synthetic self-test: build a small big-endian multi-page TIFF with the same
layout as the pinned OME-TIFF (IFD, out-of-line values, contiguous 1-row
strips per page) and check that oct_tiff.check_plane_block and the
independent verify_planes.assemble_plane decode it byte-exactly, and that
corrupted layouts / off-lattice values are rejected."""
import os
import struct
import sys

sys.dont_write_bytecode = True  # -I ignores PYTHONDONTWRITEBYTECODE
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oct_tiff  # noqa: E402
import verify_planes  # noqa: E402

W, H, NZ = 7, 5, 3
DESC_LEN = 66
IFD_LEN = 2 + 16 * 12 + 4
IFD_AREA = IFD_LEN + DESC_LEN + 8 * H + 16 + 22
STRIDE = IFD_AREA + W * H
TAIL_OFF = 8 + NZ * STRIDE
TAIL_LEN = 40
GEOM = {"width": W, "height": H, "nz": NZ, "stride": STRIDE, "first_ifd": 8,
        "tail_offset": TAIL_OFF, "tail_length": TAIL_LEN}


def entry(tag, typ, count, value):
    if isinstance(value, bytes):
        return struct.pack(">HHI4s", tag, typ, count, value)
    if typ == 3 and count == 1:
        return struct.pack(">HHIHH", tag, typ, count, value, 0)
    return struct.pack(">HHII", tag, typ, count, value)


def page_block(k, pixels, mutate=None):
    base = 8 + k * STRIDE
    p_desc = base + IFD_LEN
    p_offs = p_desc + DESC_LEN
    p_cnts = p_offs + 4 * H
    p_xres = p_cnts + 4 * H
    p_yres = p_xres + 8
    p_sw = p_yres + 8
    data = base + IFD_AREA
    offs = [data + i * W for i in range(H)]
    cnts = [W] * H
    vals = {"compression": 1, "next": base + STRIDE if k < NZ - 1 else 0}
    if mutate:
        mutate(vals, offs, cnts)
    desc_entry = entry(270, 2, TAIL_LEN, TAIL_OFF) if k == 0 else entry(270, 2, DESC_LEN, p_desc)
    ents = [
        entry(256, 4, 1, W), entry(257, 4, 1, H), entry(258, 3, 1, 8),
        entry(259, 3, 1, vals["compression"]), entry(262, 3, 1, 1), desc_entry,
        entry(273, 4, H, p_offs), entry(277, 3, 1, 1), entry(278, 4, 1, 1),
        entry(279, 4, H, p_cnts), entry(282, 5, 1, p_xres), entry(283, 5, 1, p_yres),
        entry(284, 3, 1, 1), entry(296, 3, 1, 3), entry(305, 2, 22, p_sw), entry(339, 3, 1, 1),
    ]
    out = struct.pack(">H", len(ents)) + b"".join(ents) + struct.pack(">I", vals["next"])
    desc = (b"ImageJ=\nimages=3\n" + b"x" * DESC_LEN)[:DESC_LEN - 1] + b"\x00"
    out += desc + struct.pack(f">{H}I", *offs) + struct.pack(f">{H}I", *cnts)
    out += struct.pack(">II", 0, 1000) * 2 + oct_tiff.SOFTWARE
    assert len(out) == IFD_AREA, len(out)
    return out + pixels


def expect_reject(fn, label):
    try:
        fn()
    except (oct_tiff.LayoutError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main():
    lat = oct_tiff.LATTICE
    assert len(lat) == 46 and lat[:5] == (0, 5, 11, 17, 22) and lat[-3:] == (244, 250, 255)
    assert lat == tuple(sorted(verify_planes.LATTICE))
    for k in range(NZ):
        pixels = bytes(lat[(i * 7 + k * 3) % 46] for i in range(W * H))
        block = page_block(k, pixels)
        got = oct_tiff.check_plane_block(block, k, GEOM)
        assert got == pixels, "slice decode mismatch"
        got2 = verify_planes.assemble_plane(block, 8 + k * STRIDE, W, H)
        assert got2 == pixels, "independent strip decode mismatch"
        st = oct_tiff.plane_stats(pixels)
        d = verify_planes.describe(pixels)
        for key in ("distinct_values", "min", "max", "zero_count", "mean"):
            assert st[key] == d[key], key
        assert st["off_lattice_count"] == 0 and d["off_lattice"] == []
    pixels = bytes(lat[i % 46] for i in range(W * H))

    def m_comp(v, o, c):
        v["compression"] = 5

    def m_gap(v, o, c):
        o[2] += 1

    def m_count(v, o, c):
        c[3] = W - 1

    def m_next(v, o, c):
        v["next"] += 4

    for label, mut in (("compression", m_comp), ("strip gap", m_gap),
                       ("strip count", m_count), ("next pointer", m_next)):
        expect_reject(lambda: oct_tiff.check_plane_block(page_block(1, pixels, mut), 1, GEOM), label)
    expect_reject(lambda: oct_tiff.check_plane_block(page_block(1, pixels), 2, GEOM), "wrong page index")
    expect_reject(lambda: oct_tiff.check_plane_block(page_block(1, pixels)[:-1], 1, GEOM), "short block")
    bad = bytearray(oct_tiff.LATTICE_BYTES * 40)
    bad[17] = 6
    assert oct_tiff.plane_stats(bytes(bad))["off_lattice_count"] == 1
    assert verify_planes.describe(bytes(bad))["off_lattice"] == [6]
    expect_reject(lambda: oct_tiff.check_plane_values(bytes(bad), 0), "off-lattice value")
    expect_reject(lambda: oct_tiff.check_plane_values(bytes(1000) + oct_tiff.LATTICE_BYTES, 0), "mostly-zero plane")
    expect_reject(lambda: oct_tiff.check_plane_values(bytes([5, 11]) * 1000, 0), "few-code plane")
    oct_tiff.check_plane_values(oct_tiff.LATTICE_BYTES * 100, 0)
    # Header and OME-XML tail checks.
    oct_tiff.check_header(b"MM\x00*\x00\x00\x00\x08")
    expect_reject(lambda: oct_tiff.check_header(b"II*\x00\x08\x00\x00\x00"), "little-endian header")
    td = "".join(f'<TiffData FirstC="0" FirstT="0" FirstZ="{z}" IFD="{z}" PlaneCount="1"></TiffData>'
                 for z in range(oct_tiff.NZ))
    xml = ('<?xml version="1.0"?><OME><Image ID="Image:0"><Pixels DimensionOrder="XYCZT" SizeC="1" '
           'SizeT="1" SizeX="1230" SizeY="1271" SizeZ="627" Type="uint8">' + td + "</Pixels></Image></OME>")
    raw = xml.encode()
    raw += b"\x00" * (oct_tiff.TAIL_LENGTH - len(raw))
    oct_tiff.check_tail(raw)
    expect_reject(lambda: oct_tiff.check_tail(raw.replace(b'Type="uint8"', b'Type="int16"')), "OME type")
    print("selftest ok")


if __name__ == "__main__":
    main()
