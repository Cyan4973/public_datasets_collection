#!/usr/bin/env python3
"""Synthetic MAPZ self-test for re_octree.py.

Builds small maps with a writer that mirrors worldio.cpp writemap()/savec(),
pvs.cpp savepvs() and blend.cpp saveblendmap(), covering: every variable type
(including an unknown type id and an empty name), texmru, linking and
non-linking entities (with the pre-v56 type shifts), vslot runs and changed
slots (shader params with palettes, multi-word bits, a high-word bit), every
octsav kind and flag (children, empty, solid, normal, material 0x40, merged
0x80, surfaces 0x20 with every vertex-payload shape), a PVS with water planes
and a two-level view-cell tree, and both blendmap kinds.  The parser must
return exactly the NORMAL cubes' edges and reject truncated, padded or
corrupted variants.
"""
import gzip
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import re_octree as R  # noqa: E402


class W:
    def __init__(self):
        self.b = bytearray()

    def i32(self, v): self.b += struct.pack("<i", v)
    def u32(self, v): self.b += struct.pack("<I", v)
    def u16(self, v): self.b += struct.pack("<H", v)
    def u64(self, v): self.b += struct.pack("<Q", v)
    def f32(self, v): self.b += struct.pack("<f", v)
    def u8(self, v): self.b.append(v)
    def raw(self, x): self.b += x


def edges_of(seed):
    # valid edge bytes (start <= end <= 8), deterministic
    out = bytearray()
    for k in range(12):
        s = (seed * 7 + k * 3) % 9
        e = s + ((seed + k) % (9 - s))
        out.append(s | (e << 4))
    return bytes(out)


def write_leaf(w, kind, flags, seed, expect):
    """kind: 'empty' | 'solid' | 'normal'; flags subset of {'mat','merged','surf'}."""
    o = {"empty": R.OCT_EMPTY, "solid": R.OCT_SOLID, "normal": R.OCT_NORMAL}[kind]
    if "mat" in flags:
        o |= 0x40
    if "merged" in flags:
        o |= 0x80
    if "surf" in flags:
        o |= 0x20
    w.u8(o)
    if kind == "normal":
        e = edges_of(seed)
        w.raw(e)
        expect += e
    for j in range(6):
        w.u16(seed + j)
    if "mat" in flags:
        w.u16(3)
    if "merged" in flags:
        w.u8(0x15)
    if "surf" in flags:
        # faces: (vertmask, numverts, payload bytes)
        faces = [
            (0x00, 0x04, b""),                        # implicit verts, 4 corners
            (0x04 | 0x01, 0x04, b"\x01" * 8),          # merged quad shortcut: 4 ushorts
            (0x04 | 0x80 | 0x08, 0x03, b"\x02" * (3 * 4) + b"\x03" * 2),  # xyz per vert + shared norm
            (0x80, 0x04, b"\x04" * (4 * 2)),          # per-vert norm only
            (0x04 | 0x80, 0x05, b"\x05" * (5 * 6)),   # xyz + norm per vert
            (0x02, 0x00, b""),                        # unused face (numverts 0)
        ]
        surfmask = 0x3F
        total = sum(f[1] & 15 for f in faces)
        w.u8(surfmask)
        w.u8(total)
        for vm, nv, payload in faces:
            w.u8(vm)
            w.u8(nv)
            w.raw(payload)


def write_octree(w, expect, depth_children=2):
    seed = [1]

    def nxt():
        seed[0] += 1
        return seed[0]

    def level(depth):
        plan = [("children",), ("empty", ("mat",)), ("solid", ("surf", "merged")),
                ("normal", ()), ("normal", ("mat", "merged", "surf")), ("empty", ()),
                ("normal", ("surf",)), ("solid", ("mat",))]
        for item in plan:
            if item[0] == "children":
                if depth > 0:
                    w.u8(R.OCT_CHILDREN)
                    level(depth - 1)
                else:
                    write_leaf(w, "normal", ("merged",), nxt(), expect)
            else:
                write_leaf(w, item[0], item[1], nxt(), expect)

    level(depth_children)


def write_blendtree(w, shape, legacy=False):
    if shape == "solid":
        w.u8(1); w.u8(0x7F)
    elif shape == "image":
        w.u8(2); w.raw(bytes(range(256)) * (16 if legacy else 1))
    else:
        w.u8(0)
        for s in shape:
            write_blendtree(w, s, legacy)


def build_map(version=61, gamever=299, with_pvs=True, blendmap=2, worldsize=1024):
    expect = bytearray()
    numpvs = 2 if with_pvs else 0
    numvslots = 6
    ents = []  # (stored type, numattr, links or None)
    w = W()
    w.raw(b"MAPZ")
    w.i32(version)
    w.i32(44)
    body = W()
    # vars
    vars_ = [("maptitle", 2, "Synthetic"), ("mapauthor", 2, "Self Test"), ("fog", 0, 4000),
             ("fogdensity", 1, 0.5), ("oddtype", 7, None), ("", None, None)]
    if version < 60:
        vars_.append(("grassheight", 0, 4))
    if version < 58:
        vars_.append(("grassscale", 1, 2.0))
    body.i32(len(vars_))
    for name, t, val in vars_:
        body.i32(len(name))
        if not name:
            continue
        body.raw(name.encode() + b"\0")
        body.i32(t)
        if t == 0:
            body.i32(val)
        elif t == 1:
            body.f32(val)
        elif t == 2:
            s = val.encode()
            body.i32(len(s)); body.raw(s + b"\0")
    # texmru
    body.u16(3); body.u16(1); body.u16(2); body.u16(7)
    # entities: LIGHT (links >= 59), DECAL (never), TELEPORT (links >= 50), type 13
    # (WORLDCOL from v56, links >= 282; before v56 it is WEAPON, links >= 59), out-of-range type 40
    spec = [(1, 13), (8, 13), (15, 17), (13, 7), (40, 2), (12, 9)]
    for stored, nattr in spec:
        body.f32(1.0); body.f32(2.0); body.f32(3.0)
        body.u8(stored); body.raw(b"\0\0\0")
        body.i32(nattr)
        for k in range(nattr):
            body.i32(k)
        t = stored
        if version < 52 and t >= 11: t += 1
        if version < 55 and t >= 12: t += 1
        if version < 56 and t >= 13: t += 1
        if R.maylink(t, gamever):
            body.i32(2); body.i32(0); body.i32(2)
    numents = len(spec)
    # vslots: 2 unchanged, 1 changed, 1 changed, 2 unchanged
    body.i32(-2)
    for variant in (0, 1):
        bits0 = (1 << 0) | (1 << 1) | (1 << 7) | (1 << 10) | (1 << 14) | (1 << 33)
        bits1 = (1 << (70 - 64)) if variant else 0
        if version < 58:
            bits0 &= 0x7FFFFFFF  # one int of changed bits before v58
            body.i32(bits0)
            bits1 = 0
        else:
            body.i32(0)
            body.u64(bits0)
            if version >= 59:
                body.u64(bits1)
            else:
                bits1 = 0
        body.i32(-1)  # prev
        flags = 2 | (0x8000 if variant else 0)
        body.u16(flags)
        for nm in (b"specscale", b"glowcolor"):
            body.u16(len(nm)); body.raw(nm)
            for k in range(4):
                body.f32(0.25 * k)
            if flags & 0x8000:
                body.i32(1); body.i32(2)
        words = sum(R.VSLOT_WORDS[b] for b in range(1, 64) if (bits0 >> b) & 1)
        words += sum(R.VSLOT_WORDS[b] for b in range(64, 78) if (bits1 >> (b - 64)) & 1)
        for k in range(words):
            body.i32(1000 + k)
    body.i32(-2)
    # octree
    write_octree(body, expect)
    # pvs
    if with_pvs:
        lens = [9, 18]
        body.u32(sum(lens) | 0x80000000)
        body.u32(2); body.i32(64); body.i32(-1)
        for ln in lens:
            body.u16(ln)
        body.raw(b"\x11" * sum(lens))
        # view cells: root leafmask 0xFE -> child 0 is a node of 8 leaves
        body.u8(0xFE)
        body.u8(0xFF)
        for k in range(8):
            body.i32(k % 2)
        for k in range(7):
            body.i32(-1 if k == 3 else 1)
    if blendmap == 2:
        body.i32(1); body.i32(5)
        write_blendtree(body, ["solid", "image", "solid", ["solid", "image", "solid", "solid"]])
        body.i32(0)
        body.i32(2); body.i32(-1); write_blendtree(body, "solid"); body.i32(3); write_blendtree(body, "image")
    elif blendmap == 1:
        write_blendtree(body, ["image", "solid", "solid", "solid"], legacy=True)
    hdr = struct.pack("<7i", worldsize, numents, numpvs, blendmap, numvslots, gamever, 1) + b"fps\0"
    w.raw(hdr)
    w.raw(body.b)
    return bytes(w.b), bytes(expect)


def must_fail(raw_plain, label):
    try:
        R.parse_map(gzip.compress(raw_plain))
    except R.MapError:
        return
    raise SystemExit(f"selftest FAIL: {label} was accepted")


def main():
    cases = [(61, 299, True, 2), (59, 288, False, 2), (58, 287, True, 1),
             (56, 282, False, 1), (55, 279, True, 0), (52, 262, False, 1), (50, 252, False, 0)]
    for version, gamever, pvs, bm in cases:
        plain, expect = build_map(version, gamever, pvs, bm)
        info, edges = R.parse_map(gzip.compress(plain))
        if bytes(edges) != expect:
            raise SystemExit(f"selftest FAIL: v{version} edges differ")
        if info["maptitle"] != "Synthetic" or info["mapauthor"] != "Self Test":
            raise SystemExit("selftest FAIL: string variables")
        if info["cubes_normal"] * 12 != len(expect) or info["cubes_children"] != 2:
            raise SystemExit("selftest FAIL: cube counts")
        if info["cubes_material"] == 0 or info["cubes_merged"] == 0 or info["cubes_with_surfaces"] == 0:
            raise SystemExit("selftest FAIL: flag coverage")
        if pvs and info["pvs_waterplanes"] != 2:
            raise SystemExit("selftest FAIL: pvs")
        if R.invalid_edge_count(edges):
            raise SystemExit("selftest FAIL: synthetic edges flagged invalid")
        ax = [R.axis_group(edges, a) for a in range(3)]
        m = len(edges) // 12
        for a in range(3):
            for c in range(m):
                if ax[a][4 * c:4 * c + 4] != edges[12 * c + 4 * a:12 * c + 4 * a + 4]:
                    raise SystemExit("selftest FAIL: axis_group")
        must_fail(plain[:-1], f"v{version} truncated by one byte")
        must_fail(plain + b"\0", f"v{version} one trailing byte")
    plain, _ = build_map(61)
    info, _ = R.parse_map(gzip.compress(plain))
    off = info["octree_offset"]
    bad = bytearray(plain); bad[off] = 0x05
    must_fail(bytes(bad), "octsav type 5")
    bad = bytearray(plain); bad[off] = 0x08
    must_fail(bytes(bad), "unused octsav bit")
    bad = bytearray(plain); bad[4:8] = struct.pack("<i", 62)
    must_fail(bytes(bad), "map version 62")
    bad = bytearray(plain); bad[8:12] = struct.pack("<i", 40)
    must_fail(bytes(bad), "headersize 40")
    bad = bytearray(plain); bad[:4] = b"OCTA"
    must_fail(bytes(bad), "wrong magic")
    try:
        R.parse_map(plain)
    except R.MapError:
        pass
    else:
        raise SystemExit("selftest FAIL: uncompressed stream accepted")
    if R.invalid_edge_count(bytes([0x80, 0x00, 0x88, 0x84, 0x40])) != 0:
        raise SystemExit("selftest FAIL: valid codes flagged")
    if R.invalid_edge_count(bytes([0x08, 0x90, 0x34])) != 3:
        raise SystemExit("selftest FAIL: invalid codes not flagged")
    valid = [v for v in range(256) if (v & 15) <= (v >> 4) <= 8]
    if len(valid) != 45:
        raise SystemExit("selftest FAIL: valid code count")
    print(f"selftest=ok cases={len(cases)} valid_codes={len(valid)}")


if __name__ == "__main__":
    main()
