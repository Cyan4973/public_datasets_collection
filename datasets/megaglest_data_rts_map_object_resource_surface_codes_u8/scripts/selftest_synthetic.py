#!/usr/bin/env python3
"""Synthetic self-test of the MegaGlest map parser (run by build.sh first).

Writes maps in the layout of MapPreview::saveToFile (v1 and v2 headers,
non-square grids), checks that both the sequential parser and the independent
tail-slicing extractor recover the exact layers in stored order (j outer,
i inner), and that malformed files are rejected rather than clamped.
"""
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import megaglest_layers as M  # noqa: E402


def make_map(version, w, h, factions, surf, obj, heights=None, title=b"T", author=b"A", trailing=b""):
    hdr = struct.pack("<6i", version, factions, w, h, 3, 4)
    hdr += title.ljust(128, b"\0") + author.ljust(128, b"\0")
    if version == 2:
        desc = b"short".ljust(128, b"\0") + struct.pack("<3i", 0x4D454741, 0, 30) + b"\0" * 116
    else:
        desc = b"long description".ljust(256, b"\0")
    assert len(desc) == 256
    hdr += desc
    assert len(hdr) == 536
    starts = b"".join(struct.pack("<2i", k, k + 1) for k in range(factions))
    hts = struct.pack("<%df" % (w * h), *(heights or [float(10 + (k % 7)) for k in range(w * h)]))
    return hdr + starts + hts + bytes(surf) + bytes(obj) + trailing


def expect_fail(data, what):
    try:
        M.parse_map(data)
    except M.MapError:
        return
    raise SystemExit(f"selftest FAIL: {what} was accepted")


def main():
    rng = random.Random(1234)
    for version, w, h, f in ((1, 7, 5, 2), (2, 5, 7, 8), (2, 16, 16, 4), (1, 3, 9, 1)):
        n = w * h
        # value at cell (i, j) is a function of the position, stored j outer, i inner
        surf = [1 + ((i + 2 * j) % 5) for j in range(h) for i in range(w)]
        obj = [rng.choice([0, 0, 0, 1, 4, 10, 11, 15]) for _ in range(n)]
        data = make_map(version, w, h, f, surf, obj, title=b"Synth", author=b"Me")
        m = M.parse_map(data)
        assert (m["version"], m["width"], m["height"], m["max_factions"]) == (version, w, h, f)
        assert m["title"] == "Synth" and m["author"] == "Me"
        assert m["layers"]["surface_class_codes_u8"] == bytes(surf)
        assert m["layers"]["object_resource_codes_u8"] == bytes(obj)
        assert m["start_locations"] == [[k, k + 1] for k in range(f)]
        # row order: cell (i=1, j=0) is element 1, cell (i=0, j=1) is element w
        assert m["layers"]["surface_class_codes_u8"][1] == 1 + 1 and m["layers"]["surface_class_codes_u8"][w] == 1 + 2
        v2, f2, w2, h2, lay = M.independent_layers(data)
        assert (v2, f2, w2, h2) == (version, f, w, h)
        assert lay == m["layers"]
        # rejections
        expect_fail(data + b"\0", "trailing byte")
        expect_fail(data[:-1], "truncated file")
        expect_fail(struct.pack("<i", 3) + data[4:], "version 3")
        expect_fail(make_map(version, w, h, f, [0] + surf[1:], obj), "surface 0")
        expect_fail(make_map(version, w, h, f, [6] + surf[1:], obj), "surface 6")
        expect_fail(make_map(version, w, h, f, surf, [16] + obj[1:]), "object 16")
        expect_fail(make_map(version, w, h, f, surf, [0xFF] + obj[1:]), "object -1 (int8)")
        expect_fail(make_map(version, w, h, f, surf, obj, heights=[float("nan")] * n), "NaN heights")
        expect_fail(struct.pack("<2i", version, 9) + data[8:], "maxFactions 9")
    stats = M.layer_stats(bytes([0, 0, 0, 1, 11]))
    assert stats["zero_fraction"] == 0.6 and stats["mode_value"] == 0 and stats["distinct_values"] == 3
    # equal-cell fraction used by the near-duplicate rule, against a plain count
    rng = random.Random(7)
    for n in (1, 7, 4096):
        x = bytes(rng.randrange(0, 6) for _ in range(n))
        y = bytes(v if rng.random() < 0.9 else rng.randrange(0, 6) for v in x)
        ref = sum(1 for p, q in zip(x, y) if p == q) / n
        assert M.equal_cell_fraction(x, y) == ref, (n, M.equal_cell_fraction(x, y), ref)
        assert M.equal_cell_fraction(x, x) == 1.0
    assert M.equal_cell_fraction(b"\x00\x01\x00\x00", b"\x00\x00\x00\x01") == 0.5
    print("selftest ok: v1/v2 headers, non-square grids, row order, tail extractor, 9 rejection cases, "
          "equal-cell fraction")


if __name__ == "__main__":
    main()
