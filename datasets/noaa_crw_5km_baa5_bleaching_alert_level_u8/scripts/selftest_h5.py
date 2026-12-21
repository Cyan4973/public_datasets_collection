#!/usr/bin/env python3
"""Synthetic self-test for the uint8 readers in crw_baa5.py.

Adapted from datasets/noaa_crw_5km_degree_heating_week_i16/scripts/selftest_h5.py
(same from-scratch HDF5 writer: superblock v0, version-1 object headers with a
continuation block, old-style symbol-table root group (local heap + v1 B-tree
type 0 + SNOD), version-1 attribute messages, version-1 filter pipeline,
Fill Value message v2, v3 chunked layout padded to 8 bytes), but writing
uint8 variables with a shuffle(1)+deflate pipeline, like the CRW BAA5 files.

The readers are exercised on a small (1, R, C) grid by monkey-patching the
module's ROWS / COLS.  Two geometries are tested: one whose chunks tile the
grid exactly (like the real 2x2 chunk layout) and one with ragged edge
chunks.  Both routes (read_u8_grid: slice unshuffle; read_grid_independent:
interleave unshuffle) must return the exact grid.  Missing chunks, signed /
16-bit datatypes, a wrong shuffle element size, a missing shuffle filter,
truncated chunks, skipped-filter masks and a wrong HDF5 fill value must be
rejected.  sample_stats / check_policy / fill_matches_mask are checked on
tiny inputs.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import itslive_h5 as X  # noqa: E402
import crw_baa5 as C  # noqa: E402
from h5lite import UNDEF, H5Error  # noqa: E402

U8 = bytes.fromhex("100000000100000000000800")
I8 = bytes.fromhex("100800000100000000000800")
U16 = bytes.fromhex("100000000200000000001000")
FILL = 251


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def add(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(data)
        return addr

    def reserve(self, size: int) -> int:
        return self.add(b"\x00" * size)

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data


def v1_messages(msgs: list[tuple[int, bytes]]) -> bytes:
    return b"".join(struct.pack("<HHB3x", t, len(pad8(p)), 0) + pad8(p) for t, p in msgs)


def v1_header(w: Writer, msgs: list[tuple[int, bytes]], split: int | None = None) -> int:
    first, rest = (msgs, []) if split is None else (msgs[:split], msgs[split:])
    count = len(msgs)
    body_len = len(v1_messages(first)) + (8 + 16 if rest else 0)
    addr = w.reserve(16 + body_len)
    if rest:
        count += 1
        cont_block = v1_messages(rest)
        cont_addr = w.add(cont_block)
        first = first + [(0x10, struct.pack("<QQ", cont_addr, len(cont_block)))]
    body = v1_messages(first)
    w.put(addr, struct.pack("<BBHII", 1, 0, count, 1, len(body)) + b"\x00" * 4 + body)
    return addr


def dataspace_v1(dims: tuple[int, ...]) -> bytes:
    return bytes([1, len(dims), 0, 0]) + b"\x00" * 4 + struct.pack(f"<{len(dims)}Q", *dims)


def attr_v1(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace_v1(dims) if dims else bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (bytes([1, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space))
            + pad8(raw_name) + pad8(datatype) + pad8(space) + data)


def str_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attr_v1(name, bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(raw)), (), raw)


def filters_v1(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([1, len(entries)]) + b"\x00" * 6
    for fid, values in entries:
        out += struct.pack("<HHHH", fid, 0, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
        if len(values) % 2:
            out += b"\x00" * 4
    return out


def shuffle(data: bytes, element: int) -> bytes:
    return b"".join(data[j::element] for j in range(element))


def grid_values(rows: int, cols: int, seed: int) -> bytes:
    """Blobby BAA-like codes: 251 on a 'land' band, levels 0..7 elsewhere."""
    out = bytearray(rows * cols)
    for y in range(rows):
        for x in range(cols):
            if (x // 7 + y // 5 + seed) % 4 == 0:
                out[y * cols + x] = FILL
            else:
                out[y * cols + x] = (x * 3 + y * 5 + seed + (x * y) % 11) % 8
    return bytes(out)


def mask_for(grid: bytes) -> bytes:
    """Pixel-class mask: 0 water where grid != FILL, else land(1)/missing(2)/ice(4) cycling."""
    return bytes(0 if v != FILL else (1, 2, 4)[i % 3] for i, v in enumerate(grid))


def chunk_bytes(vals: bytes, rows: int, cols: int, r0: int, c0: int, cr: int, cc: int) -> bytes:
    out = bytearray([FILL]) * (cr * cc)
    for r in range(cr):
        if r0 + r >= rows:
            break
        w = min(cc, cols - c0)
        out[r * cc:r * cc + w] = vals[(r0 + r) * cols + c0:(r0 + r) * cols + c0 + w]
    return bytes(out)


def chunked_var(w: Writer, vals: bytes, shape: tuple[int, ...], cdims: tuple[int, ...], *,
                skip: set[tuple[int, int]] = frozenset(), datatype: bytes = U8,
                pipeline: list | None = None, cut: int = 0, mask: int = 0,
                fill: int = FILL, attrs: list[bytes] = ()) -> int:
    rows, cols = shape[-2], shape[-1]
    cr, cc = cdims[-3], cdims[-2]
    entries = []
    for r0 in range(0, rows, cr):
        for c0 in range(0, cols, cc):
            if (r0, c0) in skip:
                continue
            stored = zlib.compress(shuffle(chunk_bytes(vals, rows, cols, r0, c0, cr, cc), 1), 6)
            if cut:
                stored = stored[:-cut]
            entries.append((len(stored), (0, r0, c0, 0), w.add(stored)))
    rank = len(cdims)
    node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
    for size, offs, addr in entries:
        node += struct.pack("<II", size, mask) + struct.pack(f"<{rank}Q", *offs) + struct.pack("<Q", addr)
    node += struct.pack("<II", 0, 0) + struct.pack(f"<{rank}Q", 0, rows, cols, 0)
    btree = w.add(node)
    layout = bytes([3, 2, rank]) + struct.pack("<Q", btree) + struct.pack(f"<{rank}I", *cdims)
    fill_msg = bytes([2, 2, 2, 1]) + struct.pack("<I", 1) + bytes([fill])
    msgs = [
        (0x01, dataspace_v1(shape)),
        (0x03, datatype),
        (0x05, fill_msg),
        (0x08, layout),
        (0x0B, filters_v1(pipeline if pipeline is not None else [(2, (1,)), (1, (4,))])),
    ] + [(0x0C, a) for a in attrs]
    return v1_header(w, msgs, split=4)


def build_file(rows: int, cols: int, cr: int, cc: int, variant: str = "ok") -> tuple[bytes, bytes, bytes]:
    w = Writer()
    sb = w.reserve(96)
    names = ["baa", "decoy", "mask"]
    heap_data = bytearray(b"\x00" * 8)
    offsets = {}
    for n in names:
        offsets[n] = len(heap_data)
        heap_data += pad8(n.encode() + b"\x00")
    heap_seg = w.add(bytes(heap_data))
    heap = w.add(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_seg))
    grid = grid_values(rows, cols, 1)
    mask = mask_for(grid)
    attrs = [str_attr("units", "stress_level"), attr_v1("_FillValue", U8, (1,), bytes([FILL]))]
    kw: dict = {}
    if variant == "int8":
        kw["datatype"] = I8
    elif variant == "uint16":
        kw["datatype"] = U16
    elif variant == "shuffle2":
        kw["pipeline"] = [(2, (2,)), (1, (4,))]
    elif variant == "noshuffle":
        kw["pipeline"] = [(1, (4,))]
    elif variant == "truncated":
        kw["cut"] = 3
    elif variant == "mask":
        kw["mask"] = 1
    elif variant == "missing":
        kw["skip"] = {(cr, 0)}
    elif variant == "fill":
        kw["fill"] = 255
    addr_baa = chunked_var(w, grid, (1, rows, cols), (1, cr, cc, 1), attrs=attrs, **kw)
    addr_mask = chunked_var(w, mask, (1, rows, cols), (1, cr, cc, 1))
    addr_decoy = chunked_var(w, grid_values(16, 16, 3), (1, 16, 16), (1, 16, 16, 1))
    targets = {"baa": addr_baa, "decoy": addr_decoy, "mask": addr_mask}
    snod = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(names))
    for n in names:
        snod += struct.pack("<QQII", offsets[n], targets[n], 0, 0) + b"\x00" * 16
    snod_addr = w.add(snod)
    tree = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + struct.pack("<QQQ", 0, snod_addr, offsets[names[-1]])
    tree_addr = w.add(tree)
    root = v1_header(w, [(0x11, struct.pack("<QQ", tree_addr, heap)), (0x0C, str_attr("title", "synthetic"))])
    while len(w.buf) % 8:
        w.buf.append(0)
    eof = len(w.buf)
    sbd = (b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
           + struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
           + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", tree_addr, heap))
    w.put(sb, sbd)
    return bytes(w.buf), grid, mask


def with_geometry(rows: int, cols: int, fn):
    saved = (C.ROWS, C.COLS)
    C.ROWS, C.COLS = rows, cols
    try:
        return fn()
    finally:
        C.ROWS, C.COLS = saved


def main() -> int:
    for rows, cols, cr, cc, label in ((360, 720, 180, 360, "exact 2x2 tiling"),
                                      (301, 455, 128, 200, "ragged edge chunks")):
        raw, grid, mask = build_file(rows, cols, cr, cc)
        f = X.ItsLiveH5(raw)
        links = f.links(f.root_addr)
        assert sorted(links) == ["baa", "decoy", "mask"], links
        assert f.attributes(links["baa"])["_FillValue"] == [FILL]
        got, rep = with_geometry(rows, cols, lambda: C.read_u8_grid(f, links["baa"]))
        assert got == grid, f"{label}: read_u8_grid mismatch"
        want_chunks = -(-rows // cr) * -(-cols // cc)
        assert rep["chunks_stored"] == want_chunks, rep
        got2 = C.read_grid_independent(f, links["baa"], 1, False, rows=rows, cols=cols)
        assert got2 == grid, f"{label}: read_grid_independent mismatch"
        m1, _ = with_geometry(rows, cols, lambda: C.read_u8_grid(f, links["mask"]))
        m2 = C.read_grid_independent(f, links["mask"], 1, False, rows=rows, cols=cols)
        assert m1 == m2 == mask
        assert C.fill_matches_mask(got, m1)
        broken = bytearray(m1)
        broken[broken.index(0)] = 1
        assert not C.fill_matches_mask(got, bytes(broken))
        # wrong geometry must be rejected by both routes
        for bad in (lambda: with_geometry(rows + 1, cols, lambda: C.read_u8_grid(f, links["baa"])),
                    lambda: C.read_grid_independent(f, links["baa"], 1, False, rows=rows, cols=cols + 1)):
            try:
                bad()
            except H5Error:
                pass
            else:
                raise AssertionError("wrong geometry accepted")
        print(f"selftest ok: {label} {rows}x{cols} chunks={rep['chunks_stored']} both routes exact, mask cross-check")
    # Unshuffle routines agree for element sizes 1, 2 and 4.
    blob = bytes((i * 7 + 3) % 256 for i in range(4096))
    for elem in (1, 2, 4):
        assert C.unshuffle_interleave(shuffle(blob, elem), elem) == blob, elem
        assert C.unshuffle_slices(shuffle(blob, elem), elem) == blob, elem
    print("selftest ok: unshuffle element sizes 1/2/4")
    # Rejections.
    rows, cols, cr, cc = 360, 720, 180, 360
    for variant in ("int8", "uint16", "shuffle2", "noshuffle", "truncated", "mask", "missing", "fill"):
        bad, _g, _m = build_file(rows, cols, cr, cc, variant)
        fb = X.ItsLiveH5(bad)
        lb = fb.links(fb.root_addr)
        for route, fn in (("build", lambda: with_geometry(rows, cols, lambda: C.read_u8_grid(fb, lb["baa"]))),
                          ("verify", lambda: C.read_grid_independent(fb, lb["baa"], 1, False, rows=rows, cols=cols))):
            if variant == "fill" and route == "verify":
                continue  # the verify route does not read the HDF5 fill value
            try:
                fn()
            except (H5Error, zlib.error):
                pass
            else:
                raise AssertionError(f"variant {variant} accepted by {route} route")
        print(f"selftest ok: rejected {variant}")
    # Stats / policy on tiny inputs.
    sample = bytes([FILL] * 5 + [0] * 3 + [1, 2, 7])
    st = C.sample_stats(sample)
    assert st["fill_count"] == 5 and st["water_count"] == 6 and st["water_zero_count"] == 3, st
    assert st["stressed_water_count"] == 3 and st["distinct_levels"] == 4 and st["out_of_set_count"] == 0, st
    assert st["level_counts"]["7"] == 1 and st["level_counts"]["5"] == 0 and st["most_common_value"] == FILL, st
    st2 = C.sample_stats(bytes([0, 1, 8, 252, FILL]))
    assert st2["out_of_set_count"] == 2, st2
    try:
        C.check_policy(st2, "synthetic")
    except ValueError:
        print("selftest ok: sample_stats / check_policy rejects out-of-set codes")
    else:
        raise AssertionError("out-of-set codes accepted")
    # v1 header message-count mismatch must be rejected.
    raw, _g, _m = build_file(64, 64, 32, 32)
    f2 = bytearray(raw)
    root = struct.unpack_from("<Q", f2, 64)[0]
    struct.pack_into("<H", f2, root + 2, 7)
    try:
        X.ItsLiveH5(bytes(f2)).links(root)
    except H5Error:
        print("selftest ok: rejected v1 header count mismatch")
    else:
        raise AssertionError("v1 header count mismatch not rejected")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
