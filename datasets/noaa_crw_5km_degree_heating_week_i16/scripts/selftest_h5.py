#!/usr/bin/env python3
"""Synthetic self-test for itslive_h5.py and the verify-route reader in crw_dhw.py.

Adapted from datasets/itslive_landsat8_greenland_velocity_pair_vxvy_i16/
scripts/selftest_itslive_h5.py (its ITS_LIVE compaction checks are replaced by
checks of crw_dhw.read_grid_independent, unshuffle_interleave and sample_stats).

Builds small HDF5 files from scratch in the *older* ITS_LIVE flavour:
superblock v0, version-1 object headers (with a continuation block), an
old-style symbol-table root group (local heap + v1 B-tree type 0 + SNOD),
version-1 attribute messages, version-1 filter pipeline shuffle(2)+deflate,
Fill Value message v2 and v3 chunked layout padded to 8 bytes.

Two int16 variables are written:

* rank-2 (rows, cols) = (1100, 700) with (512, 700) chunks (ragged last chunk
  row), one chunk deliberately not stored (must come back as the HDF5 fill);
* rank-3 (1, 1024, 1536) with (1, 512, 512) chunks, all stored.

Both unshuffle routines must return the exact grid.  Corrupted or
out-of-scope variants must be rejected.
"""
from __future__ import annotations

import array
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import itslive_h5 as X  # noqa: E402
import crw_dhw as C  # noqa: E402
from h5lite import UNDEF, H5Error  # noqa: E402

I16 = bytes.fromhex("100800000200000000001000")
I16_BE = bytes.fromhex("100900000200000000001000")
U16 = bytes.fromhex("100000000200000000001000")
FILL = -32767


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
    """Version-1 object header; messages from index ``split`` go to a continuation block."""
    first, rest = (msgs, []) if split is None else (msgs[:split], msgs[split:])
    count = len(msgs)
    cont_payload_len = 16
    body_len = len(v1_messages(first)) + (8 + cont_payload_len if rest else 0)
    addr = w.reserve(16 + body_len)
    cont_block = b""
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


def grid_values(rows: int, cols: int, seed: int) -> array.array:
    vals = array.array("h", [FILL]) * (rows * cols)
    for y in range(rows):
        for x in range(cols):
            if (x + 2 * y + seed) % 9 == 0:
                continue
            vals[y * cols + x] = ((x * 37 + y * 101 + seed * 13 + (x * y) % 97) % 20001) - 10000
    return vals


def chunk_bytes(vals: array.array, rows: int, cols: int, r0: int, c0: int, cr: int, cc: int) -> bytes:
    out = array.array("h", [FILL]) * (cr * cc)
    for r in range(cr):
        for c in range(cc):
            if r0 + r < rows and c0 + c < cols:
                out[r * cc + c] = vals[(r0 + r) * cols + c0 + c]
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def chunked_var(w: Writer, vals: array.array, shape: tuple[int, ...], cdims: tuple[int, ...], *,
                skip: set[tuple[int, int]] = frozenset(), datatype: bytes = I16,
                pipeline: list | None = None, cut: int = 0, mask: int = 0, attrs: list[bytes] = ()) -> int:
    rows, cols = shape[-2], shape[-1]
    cr, cc = cdims[-3], cdims[-2]
    lead = len(shape) - 2
    entries = []
    for r0 in range(0, rows, cr):
        for c0 in range(0, cols, cc):
            if (r0, c0) in skip:
                continue
            stored = zlib.compress(shuffle(chunk_bytes(vals, rows, cols, r0, c0, cr, cc), 2), 6)
            if cut:
                stored = stored[:-cut]
            entries.append((len(stored), (0,) * lead + (r0, c0, 0), w.add(stored)))
    rank = len(cdims)
    node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
    for size, offs, addr in entries:
        node += struct.pack("<II", size, mask) + struct.pack(f"<{rank}Q", *offs) + struct.pack("<Q", addr)
    node += struct.pack("<II", 0, 0) + struct.pack(f"<{rank}Q", *((0,) * lead + (rows, cols, 0)))
    btree = w.add(node)
    layout = bytes([3, 2, rank]) + struct.pack("<Q", btree) + struct.pack(f"<{rank}I", *cdims)
    fill_msg = bytes([2, 2, 2, 1]) + struct.pack("<I", 2) + struct.pack("<h", FILL)
    msgs = [
        (0x01, dataspace_v1(shape)),
        (0x03, datatype),
        (0x05, fill_msg),
        (0x08, layout),
        (0x0B, filters_v1(pipeline if pipeline is not None else [(2, (2,)), (1, (6,))])),
    ] + [(0x0C, a) for a in attrs]
    return v1_header(w, msgs, split=4)


def build_file(variant: str = "ok") -> tuple[bytes, dict]:
    w = Writer()
    sb = w.reserve(96)
    names = ["v", "vx", "vy"]
    heap_data = bytearray(b"\x00" * 8)
    offsets = {}
    for n in names:
        offsets[n] = len(heap_data)
        heap_data += pad8(n.encode() + b"\x00")
    heap_seg = w.add(bytes(heap_data))
    heap = w.add(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_seg))

    a_rows, a_cols = 1100, 700
    b_rows, b_cols = 1024, 1536
    va = grid_values(a_rows, a_cols, 1)
    vb = grid_values(b_rows, b_cols, 2)
    decoy = grid_values(64, 64, 3)
    attrs = [str_attr("units", "meter/year"), attr_v1("_FillValue", I16, (1,), struct.pack("<h", FILL))]
    kw: dict = {}
    if variant == "bigendian":
        kw["datatype"] = I16_BE
    elif variant == "uint16":
        kw["datatype"] = U16
    elif variant == "noshuffle":
        kw["pipeline"] = [(1, (6,))]
    elif variant == "truncated":
        kw["cut"] = 3
    elif variant == "mask":
        kw["mask"] = 1
    addr_vx = chunked_var(w, va, (a_rows, a_cols), (512, 700, 2), skip={(512, 0)}, attrs=attrs, **kw)
    addr_vy = chunked_var(w, vb, (1, b_rows, b_cols), (1, 512, 512, 2), attrs=attrs)
    addr_v = chunked_var(w, decoy, (64, 64), (64, 64, 2), attrs=attrs)
    targets = {"v": addr_v, "vx": addr_vx, "vy": addr_vy}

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
    expect_a = array.array("h", va)
    for r in range(512, 1024):
        for c in range(a_cols):
            expect_a[r * a_cols + c] = FILL
    exp = {"vx": (a_rows, a_cols, expect_a), "vy": (b_rows, b_cols, vb)}
    return bytes(w.buf), exp


def to_le(vals: array.array) -> bytes:
    out = array.array("h", vals)
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def main() -> int:
    raw, exp = build_file()
    f = X.ItsLiveH5(raw)
    links = f.links(f.root_addr)
    assert sorted(links) == ["v", "vx", "vy"], links
    assert f.attributes(f.root_addr)["title"] == "synthetic"
    for name in ("vx", "vy"):
        at = f.attributes(links[name])
        assert at["units"] == "meter/year" and at["_FillValue"] == [FILL], at
        rows, cols, expected = exp[name]
        want = to_le(expected)
        for fn in (X.unshuffle2_slices, X.unshuffle2_interleave):
            r, c, got, rep = X.read_int16_grid(f, links[name], fn)
            assert (r, c) == (rows, cols), (name, r, c)
            assert got == want, f"{name}: grid mismatch with {fn.__name__}"
            assert rep["hdf5_fill"] == FILL
        print(f"selftest ok: {name} {rows}x{cols} chunks_stored={rep['chunks_stored']} missing={rep['chunks_missing']}")
        # The verify route (crw_dhw.read_grid_independent: own chunk assembly,
        # interleave unshuffle, all chunks required) must agree on the fully
        # stored rank-3 variable and reject the rank-2 one with a missing chunk.
        if name == "vy":
            got2 = C.read_grid_independent(f, links[name], 2, True, rows=rows, cols=cols)
            assert got2 == want, "independent reader mismatch"
            print(f"selftest ok: independent reader {rows}x{cols}")
        else:
            try:
                C.read_grid_independent(f, links[name], 2, True, rows=rows, cols=cols)
            except H5Error:
                print("selftest ok: independent reader rejected rank-2 / missing-chunk variable")
            else:
                raise AssertionError("independent reader accepted a rank-2 variable with a missing chunk")
    # Unshuffle routines agree for element sizes 1, 2 and 4.
    blob = bytes((i * 7 + 3) % 256 for i in range(4096))
    for elem in (1, 2, 4):
        assert C.unshuffle_interleave(shuffle(blob, elem), elem) == blob, elem
    assert X.unshuffle2_slices(shuffle(blob, 2), 2048) == blob
    print("selftest ok: unshuffle element sizes 1/2/4")
    # Policy stats on a tiny synthetic DHW-like grid.
    vals = array.array("h", [C.FILL] * 6 + [0] * 3 + [5, 17000, 250])
    st = C.sample_stats(to_le(vals))
    assert st["fill_count"] == 6 and st["water_count"] == 6 and st["water_zero_count"] == 3, st
    assert st["valid_min"] == 0 and st["valid_max"] == 17000 and st["values_above_valid_max_10000"] == 1, st
    assert st["most_common_value"] == C.FILL and st["negative_non_fill"] == 0, st
    print("selftest ok: sample_stats")
    for variant in ("bigendian", "uint16", "noshuffle", "truncated", "mask"):
        bad, _ = build_file(variant)
        fb = X.ItsLiveH5(bad)
        try:
            X.read_int16_grid(fb, fb.links(fb.root_addr)["vx"])
        except (H5Error, zlib.error):
            print(f"selftest ok: rejected {variant}")
        else:
            raise AssertionError(f"variant {variant} was not rejected")
    # v1 header message-count mismatch must be rejected.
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
