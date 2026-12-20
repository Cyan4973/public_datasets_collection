"""Synthetic self-test of both layer-file decode paths and the frame rule.

1. MAT v5: little-endian 'IM' header, one miCOMPRESSED element holding the
   1x1 struct 'Layer' with the NIST fields (plus Website/ContactEmail),
   small-data-element tags, column-major uint16 RadiantTemp(126,360,N).
2. MAT v7.3: 512-byte MATLAB userblock + HDF5 superblock v0 (base 512, EOF
   address = file size, as MATLAB writes it), v1 object headers, old-style
   groups /Layer/{RadiantTemp, RawFrameNumber, ...}, RadiantTemp as HDF5
   uint16 (N, 360, 127) deflate-chunked (1, 160, 127) with a padded column
   edge chunk and a two-level chunk B-tree, RawFrameNumber (1, N) f64.

Each file is wrapped as a deflated zip local-file record. Checks that the
build parser (ambench18_lib/mat73) and the independent verify parser
(verify_lib) recover every frame byte-exactly, agree on the active-frame
selection, and reject corrupted records, big-endian MAT headers, shuffle
filters and wrong datatypes.
Run: python3 -I scripts/selftest.py
"""
from __future__ import annotations

import array
import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ambench18_lib as L  # noqa: E402
import verify_lib as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
COLS = 360


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 8)


def expect_error(fn, what):
    try:
        fn()
    except Exception:
        return
    raise AssertionError(f"{what} was not rejected")


def make_frames(n: int, rows: int, seed: int) -> list[bytes]:
    rnd = random.Random(seed)
    fv = rows * COLS
    frames = []
    for k in range(n):
        fr = array.array("H", [0]) * fv
        hot = [0, 3, 200, 700][k % 4]  # frames 3, 7, ... active (>= 1% nonzero)
        for _ in range(hot):
            r, c = rnd.randrange(rows), rnd.randrange(COLS)
            fr[c * rows + r] = rnd.randrange(545, 1196)  # column-major: row index fastest
        frames.append(fr.tobytes())
    return frames


# ------------------------------------------------------------- MAT v5 ----

def el(t: int, data: bytes, small_ok: bool = True) -> bytes:
    if small_ok and len(data) <= 4:
        return struct.pack("<HH", t, len(data)) + data + b"\x00" * (4 - len(data))
    return struct.pack("<II", t, len(data)) + pad8(data)


def matrix(cls: int, dims, name: str, body: bytes) -> bytes:
    payload = el(6, struct.pack("<II", cls, 0), small_ok=False) + \
        el(5, struct.pack(f"<{len(dims)}i", *dims), small_ok=False) + el(1, name.encode()) + body
    return struct.pack("<II", 14, len(payload)) + payload


def num(cls: int, mi: int, fmt: str, vals, dims=None) -> bytes:
    return matrix(cls, dims or [1, len(vals)], "", el(mi, struct.pack(f"<{len(vals)}{fmt}", *vals)))


def char(s: str) -> bytes:
    return matrix(4, [1, len(s)], "", el(4, struct.pack(f"<{len(s)}H", *map(ord, s))))


def make_v5(frames: list[bytes]) -> bytes:
    n = len(frames)
    fields = [
        ("FileName", char("AMBench_625_Build9_Layer05.mat")),
        ("Website", char("nist.gov/ambench")),
        ("ContactEmail", char("x@example.org")),
        ("Material", char("IN625")),
        ("LaserPower", num(11, 4, "H", [195], [1, 1])),
        ("ScanSpeed", num(11, 4, "H", [800], [1, 1])),
        ("LayerThickness", num(9, 2, "B", [20], [1, 1])),
        ("HatchSpacing", num(11, 4, "H", [100], [1, 1])),
        ("Resolution", num(7, 7, "f", [36.0, 34.5])),
        ("SHvariable_A", num(6, 9, "d", [2.655])),
        ("SHvariable_B", num(6, 9, "d", [-800.7])),
        ("SHvariable_C", num(6, 5, "i", [1940000])),  # double stored as miINT32, as in the real files
        ("RawFrameNumber", num(13, 6, "I", list(range(1000, 1000 + n)), [n, 1])),
        ("BuildTime", num(7, 7, "f", [0.0] * (3 * n), [n, 3])),
        ("RadiantTemp", matrix(11, [126, COLS, n], "", el(4, b"".join(frames), small_ok=False))),
    ]
    flen = 32
    names = b"".join(nm.encode().ljust(flen, b"\x00") for nm, _ in fields)
    body = el(5, struct.pack("<i", flen)) + el(1, names, small_ok=False) + b"".join(b for _, b in fields)
    comp = zlib.compress(matrix(2, [1, 1], "Layer", body), 6)
    hdr = b"MATLAB 5.0 MAT-file, synthetic self-test".ljust(116, b" ") + b"\x00" * 8 + struct.pack("<H", 0x0100) + b"IM"
    return hdr + struct.pack("<II", 15, len(comp)) + comp


# ------------------------------------------------------------ MAT 7.3 ----

class H5Writer:
    def __init__(self, base=512):
        self.base = base
        self.buf = bytearray()
        self.alloc(b"\0" * 96)

    def alloc(self, data: bytes) -> int:
        addr = len(self.buf)
        self.buf += pad8(data)
        return addr

    def ohdr(self, msgs) -> int:
        body = b""
        for t, b in msgs:
            b = pad8(b)
            body += struct.pack("<HHB3x", t, len(b), 0) + b
        return self.alloc(struct.pack("<BBHII4x", 1, 0, len(msgs), 1, len(body)) + body)

    def group(self, members: dict) -> int:
        heap = b"\0" * 8
        offs = {}
        for name in members:
            offs[name] = len(heap)
            heap += pad8(name.encode() + b"\0")
        heap_data = self.alloc(heap)
        heap_addr = self.alloc(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(heap), UNDEF, heap_data))
        ents = b"".join(struct.pack("<QQII16x", offs[nm], members[nm], 0, 0) for nm in sorted(members))
        snod = self.alloc(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(members)) + ents)
        tree = self.alloc(b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                          + struct.pack("<QQQ", 0, snod, offs[sorted(members)[-1]]))
        return self.ohdr([(0x11, struct.pack("<QQ", tree, heap_addr))])

    @staticmethod
    def attr_class(cls: str) -> bytes:
        name = b"MATLAB_class\0"
        sdt = bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(cls))
        sds = struct.pack("<BBB5x", 1, 0, 0)
        return struct.pack("<BBHHH", 1, 0, len(name), len(sdt), len(sds)) + pad8(name) + pad8(sdt) + \
            pad8(sds) + cls.encode()

    def chunk_tree(self, chunks, ndim, two_level):
        # chunks: list of (offsets tuple incl. trailing 0, addr, size)
        keyfmt = "<II" + "Q" * ndim

        def leaf(group, end_key):
            body = b"".join(struct.pack(keyfmt, size, 0, *offs) + struct.pack("<Q", addr) for offs, addr, size in group)
            body += struct.pack(keyfmt, 0, 0, *end_key)
            return self.alloc(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(group), UNDEF, UNDEF) + body)

        end_key = tuple([1 << 40] * (ndim - 1) + [0])
        if two_level and len(chunks) > 1:
            half = len(chunks) // 2
            groups = [chunks[:half], chunks[half:]]
            kids = [leaf(g, end_key) for g in groups]
            body = b"".join(struct.pack(keyfmt, 0, 0, *g[0][0]) + struct.pack("<Q", kid) for g, kid in zip(groups, kids))
            body += struct.pack(keyfmt, 0, 0, *end_key)
            return self.alloc(b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF) + body)
        return leaf(chunks, end_key)

    def radiant_temp(self, frames, rows, cb, shuffle=False, signed=False):
        n = len(frames)
        chunks = []
        for k in range(n):
            for c0 in range(0, COLS, cb):
                raw = bytearray()
                for j in range(cb):
                    col = c0 + j
                    raw += frames[k][2 * col * rows:2 * (col + 1) * rows] if col < COLS else bytes(2 * rows)
                data = bytes(raw)
                if shuffle:
                    data = data[0::2] + data[1::2]
                comp = zlib.compress(data, 3)
                chunks.append(((k, c0, 0, 0), self.alloc(comp), len(comp)))
        root = self.chunk_tree(chunks, 4, two_level=True)
        dspace = struct.pack("<BBBB4x", 1, 3, 0, 0) + struct.pack("<QQQ", n, COLS, rows)
        dtype = bytes([0x10, 0x08 if signed else 0, 0, 0]) + struct.pack("<I", 2) + struct.pack("<HH", 0, 16)
        layout = struct.pack("<BBB", 3, 2, 4) + struct.pack("<Q", root) + struct.pack("<IIII", 1, cb, rows, 2)
        filt = [(2, 1, (2,)), (1, 1, (3,))] if shuffle else [(1, 1, (3,))]
        fp = struct.pack("<BB6x", 1, len(filt))
        for fid, fl, vals in filt:
            fp += struct.pack("<HHHH", fid, 0, fl, len(vals)) + struct.pack(f"<{len(vals)}I", *vals)
            if len(vals) % 2:
                fp += b"\0" * 4
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0B, fp),
                          (0x0C, self.attr_class("uint16"))])

    def raw_frame_numbers(self, vals, layout_kind="chunked"):
        n = len(vals)
        payload = struct.pack(f"<{n}d", *vals)
        dspace = struct.pack("<BBBB4x", 1, 2, 0, 0) + struct.pack("<QQ", 1, n)
        dtype = bytes([0x11, 0x20, 0x3F, 0]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
        if layout_kind == "contiguous":
            layout = struct.pack("<BBQQ", 3, 1, self.alloc(payload), len(payload))
            return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0C, self.attr_class("double"))])
        if layout_kind == "compact":
            layout = struct.pack("<BBH", 3, 0, len(payload)) + payload
            return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0C, self.attr_class("double"))])
        comp = zlib.compress(payload, 3)
        root = self.chunk_tree([((0, 0, 0), self.alloc(comp), len(comp))], 3, two_level=False)
        dspace = struct.pack("<BBBB4x", 1, 2, 0, 0) + struct.pack("<QQ", 1, n)
        dtype = bytes([0x11, 0x20, 0x3F, 0]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
        layout = struct.pack("<BBB", 3, 2, 3) + struct.pack("<Q", root) + struct.pack("<III", 1, n, 8)
        fp = struct.pack("<BB6x", 1, 1) + struct.pack("<HHHH", 1, 0, 1, 1) + struct.pack("<I", 3) + b"\0" * 4
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0B, fp),
                          (0x0C, self.attr_class("double"))])

    def finish(self, root_oh) -> bytes:
        total = self.base + len(self.buf)
        sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<QQQQ", self.base, UNDEF, total, UNDEF)
        sb += struct.pack("<QQII16x", 0, root_oh, 0, 0)
        self.buf[0:96] = sb
        ub = b"MATLAB 7.3 MAT-file, Platform: SELFTEST, Created on: synthetic HDF5 schema 1.00 ."
        ub = ub.ljust(116, b" ") + b"\x00" * 8 + struct.pack("<H", 0x0200) + b"IM"
        return ub.ljust(self.base, b"\x00") + bytes(self.buf)


def make_v73(frames, rows=127, rfn_layout="chunked", **kw) -> bytes:
    w = H5Writer()
    rt = w.radiant_temp(frames, rows, 160, **kw)
    rfn = w.raw_frame_numbers([float(i + 1) for i in range(len(frames))], rfn_layout)
    members = {name: rt for name in L.REQUIRED_FIELDS}
    members["RawFrameNumber"] = rfn
    layer = w.group(members)
    root = w.group({"Layer": layer})
    return w.finish(root)


# ---------------------------------------------------------------- zip ----

def zip_record(name: str, data: bytes) -> tuple[bytes, dict]:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = c.compress(data) + c.flush()
    crc = zlib.crc32(data) & 0xFFFFFFFF
    lh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, 0, 0, crc, len(comp), len(data), len(name), 0)
    raw = lh + name.encode() + comp
    row = {"member": name, "range_start": 1000, "range_end": 1000 + len(raw) - 1,
           "csize": len(comp), "usize": len(data), "crc32": f"{crc:08x}", "build": 9, "layer": 5}
    return raw, row


def check_file(mat: bytes, frames: list[bytes], rows: int, fmt: str) -> int:
    n = len(frames)
    raw, row = zip_record("AMBench_625_Build9_Layer05.mat", mat)
    m = L.inflate_zip_record(raw, row)
    assert m == mat
    lay = L.layer_frames(m)
    assert (lay["mat_format"], lay["rows"], lay["cols"], lay["frames"]) == (fmt, rows, COLS, n), lay["mat_format"]
    assert len(lay["raw_frame_numbers"]) == n
    if fmt == "mat_v7.3_hdf5":
        assert lay["raw_frame_numbers"] == list(range(1, n + 1)), lay["raw_frame_numbers"]
    for k in range(n):
        assert bytes(L.frame_view(lay, k)) == frames[k], f"{fmt} frame {k}"
    fv = rows * COLS
    active = [k for k in range(n) if L.frame_nonzero(lay, k) >= L.active_min_nonzero(fv)]
    assert active == [k for k in range(n) if k % 4 == 3], active
    m2 = V.inflate_record(raw, row["member"], row["csize"], row["usize"], int(row["crc32"], 16))
    rt, dims, vfmt = V.find_radiant_temp(m2)
    assert vfmt == fmt and dims == [rows, COLS, n] and rt == b"".join(frames)
    assert V.select(V.active_frames(rt, rows, n), 2) == L.select_frames(active, 2)
    bad = bytearray(raw)
    bad[-5] ^= 0xFF
    expect_error(lambda: L.inflate_zip_record(bytes(bad), row), "corrupt record (build)")
    expect_error(lambda: V.inflate_record(bytes(bad), row["member"], row["csize"], row["usize"],
                                          int(row["crc32"], 16)), "corrupt record (verify)")
    be = mat[:126] + b"MI" + mat[128:]
    expect_error(lambda: L.layer_frames(be), "big-endian header (build)")
    expect_error(lambda: V.find_radiant_temp(be), "big-endian header (verify)")
    return len(active)


def main() -> None:
    assert L.select_frames(list(range(100)), 12) == [4, 12, 20, 29, 37, 45, 54, 62, 70, 79, 87, 95]
    assert V.select(list(range(100)), 12) == L.select_frames(list(range(100)), 12)
    assert L.select_frames([1, 2, 3], 12) == [1, 2, 3]
    for n in range(1, 400, 7):
        assert V.select(list(range(n)), 12) == L.select_frames(list(range(n)), 12)

    f5 = make_frames(10, 126, 7)
    a5 = check_file(make_v5(f5), f5, 126, "mat_v5")
    f73 = make_frames(8, 127, 11)
    a73 = check_file(make_v73(f73), f73, 127, "mat_v7.3_hdf5")
    # Real Build2 TABS files store the small RawFrameNumber vector contiguous or compact.
    for lk in ("contiguous", "compact"):
        assert check_file(make_v73(f73, rfn_layout=lk), f73, 127, "mat_v7.3_hdf5") == a73, lk
    for kw, what in (({"shuffle": True}, "shuffle filter"), ({"signed": True}, "signed int16 datatype")):
        bad = make_v73(f73, **kw)
        expect_error(lambda: L.layer_frames(bad), f"{what} (build)")
        expect_error(lambda: V.find_radiant_temp(bad), f"{what} (verify)")
    print(f"selftest ok: mat_v5 frames=10 active={a5}; mat_v7.3 frames=8 active={a73} "
          f"(edge chunk, 2-level chunk B-tree; RawFrameNumber chunked/contiguous/compact); rejections ok")


if __name__ == "__main__":
    main()
