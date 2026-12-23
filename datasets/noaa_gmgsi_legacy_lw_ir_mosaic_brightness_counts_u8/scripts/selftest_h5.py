#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the GMGSI legacy LW decode.

Builds small NetCDF4-like HDF5 files from scratch that mimic the legacy
GLOBCOMPLIR_nc files: superblock 0, a version-2 root object header with a
Link Info message (no dense storage), compact Link messages and compact global
attributes, a (1, 53, 47) float32 'data' dataset (version-1 dataspace and
filter pipeline messages, version-3 chunked layout) split into 10x20 chunks
whose edge padding holds the 9.969e36 fill, chunks written to the file in
scrambled order and indexed by a depth-1 version-1 B-tree, a
shuffle(4)+deflate pipeline, and decoy float32 'lat'/'lon' datasets of the
same shape with non-count values.  Both decoders (build and verify) must
return the exact grid, and corrupted or out-of-scope variants must be
rejected, as must degenerate grids.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
F32_BE = bytes.fromhex("11211f000400000000002000170800177f000000")
F64 = bytes.fromhex("11203f000800000000004000340b00347f000000")
NY, NX, CR, CC = 53, 47, 10, 20
STAMP = "2023061517"
PAD = struct.unpack("<f", struct.pack("<I", 0x7CF00000))[0]


def string_type(size: int) -> bytes:
    return bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)


def dataspace_v1(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return bytes([1, len(dims), 1, 0, 0, 0, 0, 0]) + struct.pack(f"<{len(dims)}Q", *dims) * 2


def dataspace_v2(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def add(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(data)
        return addr


def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def ohdr(messages: list[tuple[int, bytes]], flags: int) -> bytes:
    with_order = bool(flags & 0x04)
    body = b""
    for mtype, payload in messages:
        body += struct.pack("<BHB", mtype, len(payload), 0) + (b"\x00\x00" if with_order else b"") + payload
    size_len = 1 << (flags & 0x03)
    return checksummed(b"OHDR" + bytes([2, flags]) + len(body).to_bytes(size_len, "little") + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace_v2(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, string_type(len(raw)), (), raw)


def f32_attr(name: str, value: float) -> bytes:
    return attribute(name, F32, (1,), struct.pack("<f", value))


def filters_v1(entries: list[tuple[int, str, tuple[int, ...]]]) -> bytes:
    out = bytes([1, len(entries)]) + b"\x00" * 6
    for fid, fname, values in entries:
        raw = fname.encode() + b"\x00"
        raw += b"\x00" * (-len(raw) % 8)
        out += struct.pack("<4H", fid, len(raw), 1, len(values)) + raw + struct.pack(f"<{len(values)}I", *values)
        if len(values) % 2:
            out += b"\x00" * 4
    return out


def link_message(name: str, target: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x00, len(raw)]) + raw + struct.pack("<Q", target)


def synthetic_grid(seed: int = 0) -> list[float]:
    rng = random.Random(seed)
    out = []
    for y in range(NY):
        for x in range(NX):
            if y < 2:
                v = 255  # polar cap rows
            else:
                v = 20 + (3 * x + 5 * y + rng.randrange(60)) % 230
            out.append(float(v))
    return out


def shuffle4(data: bytes) -> bytes:
    n = len(data) // 4
    return b"".join(data[k::4] for k in range(4))


def chunk_tiles(grid: list[float], pad: float) -> list[tuple[int, int, bytes]]:
    tiles = []
    for r0 in range(0, NY, CR):
        for c0 in range(0, NX, CC):
            vals = []
            for r in range(CR):
                for c in range(CC):
                    if r0 + r < NY and c0 + c < NX:
                        vals.append(grid[(r0 + r) * NX + c0 + c])
                    else:
                        vals.append(pad)
            tiles.append((r0, c0, struct.pack(f"<{len(vals)}f", *vals)))
    return tiles


def build(grid: list[float], *, filters: list | None = None, datatype: bytes = F32, stored_cut: int = 0,
          drop_chunk: bool = False, dup_chunk: bool = False, mask: int = 0, shuffle: bool = True,
          long_name: str = "0-255 Brightness Temperature", fill_attr: float = -9999.0,
          instrument: str = "GLOBCOMPLIR", time_text: str = "2023-06-15T17:00:00", pad: float = PAD,
          shape: tuple[int, int, int] = (1, NY, NX), target_name: str = "data", trailing: bool = False,
          scale_attr: bool = False) -> bytes:
    if filters is None:
        filters = [(2, "shuffle", (4,)), (1, "deflate", (5,))]
    w = Writer()
    w.add(b"\x00" * 96)  # superblock placeholder

    def chunked_dataset(values: list[float], attrs: list[bytes], seed: int, is_target: bool) -> int:
        tiles = chunk_tiles(values, pad if is_target else PAD)
        order = list(range(len(tiles)))
        random.Random(seed).shuffle(order)  # scrambled on-disk chunk order
        stored_at: dict[int, tuple[int, int]] = {}
        for i in order:
            payload = tiles[i][2]
            if not is_target or shuffle:
                payload = shuffle4(payload)
            stored = zlib.compress(payload, 5)
            if is_target and stored_cut and i == 4:
                stored = stored[:-stored_cut]
            if is_target and trailing and i == 3:
                stored += b"\x00junk"
            stored_at[i] = (w.add(stored), len(stored))
        keys = []
        for i, (r0, c0, _tile) in enumerate(tiles):
            if is_target and drop_chunk and i == len(tiles) - 1:
                continue
            m = mask if (is_target and i == 2) else 0
            keys.append((struct.pack("<II4Q", stored_at[i][1], m, 0, r0, c0, 0), stored_at[i][0]))
        if is_target and dup_chunk:
            keys.append(keys[1])
        final_key = struct.pack("<II4Q", 0, 0, 1, CR, CC, 4)
        half = len(keys) // 2
        leaves = []
        for part in (keys[:half], keys[half:]):
            body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(part), UNDEF, UNDEF)
            for key, addr in part:
                body += key + struct.pack("<Q", addr)
            leaves.append((part[0][0], w.add(body + final_key)))
        root_body = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF)
        for key, addr in leaves:
            root_body += key + struct.pack("<Q", addr)
        tree = w.add(root_body + final_key)
        layout = bytes([3, 2, 4]) + struct.pack("<Q", tree) + struct.pack("<4I", 1, CR, CC, 4)
        pipeline = filters_v1(filters if is_target else [(2, "shuffle", (4,)), (1, "deflate", (5,))])
        dtype = datatype if is_target else F32
        space = dataspace_v1(shape if is_target else (1, NY, NX))
        msgs = [(0x01, space), (0x03, dtype), (0x0B, pipeline), (0x08, layout)]
        msgs += [(0x0C, a) for a in attrs]
        return w.add(ohdr(msgs, 0x01))

    attrs = [string_attr("long_name", long_name), string_attr("type", "VISR"),
             string_attr("coordinates", "lon lat"), f32_attr("_FillValue", fill_attr), string_attr("units", "none")]
    if scale_attr:
        attrs.append(f32_attr("scale_factor", 0.5))
    target = chunked_dataset(grid, attrs, 7, True)
    lat = chunked_dataset([-60.0 + 0.37 * (i % 300) for i in range(NY * NX)],
                          [string_attr("long_name", "lat"), string_attr("units", "degrees_north")], 8, False)
    lon = chunked_dataset([-180.0 + 0.11 * (i % 3000) for i in range(NY * NX)],
                          [string_attr("long_name", "lon"), string_attr("units", "degrees_east")], 9, False)
    scalar = w.add(ohdr([(0x01, dataspace_v1((NX,))), (0x03, F32)], 0x02))
    names = {target_name: target, "lat": lat, "lon": lon, "time": scalar, "xc": scalar, "yc": scalar}
    globals_ = [string_attr("Conventions", "CF-1.4"), string_attr("Source", "McIDAS Area File"),
                string_attr("Satellite Sensor", "DERIVED DATA"), string_attr("time_coverage_start", time_text),
                string_attr("instrument_name", instrument)]
    link_info = bytes([0, 0x00]) + struct.pack("<QQ", UNDEF, UNDEF)
    root_msgs = [(0x02, link_info)] + [(0x0C, p) for p in globals_]
    root_msgs += [(0x06, link_message(n, a)) for n, a in names.items()]
    root = w.add(ohdr(root_msgs, 0x01))
    eof = len(w.buf)
    w.buf[0:96] = (b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                   + struct.pack("<4Q", 0, UNDEF, eof, UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16)
    return bytes(w.buf)


def entry_for(raw: bytes) -> dict:
    return {"filename": f"GLOBCOMPLIR_nc.{STAMP}", "size": len(raw), "time": "2023-06-15T17:00:00"}


def main(quiet: bool = False) -> None:
    import gmgsi

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    geo = gmgsi.Geometry(NY, NX, CR, CC)
    grid = synthetic_grid()
    expect = bytes(int(v) for v in grid)
    good = build(grid)
    for mode in ("build", "verify"):
        payload, meta = gmgsi.decode_file(good, entry_for(good), mode, geo)
        if payload != expect:
            raise SystemExit(f"selftest: decoded grid differs ({mode})")
        if meta["chunks"] != 18 or meta["deflate_level"] != 5:
            raise SystemExit(f"selftest: unexpected decode metadata {meta}")
    gmgsi.profile(expect, "synthetic")

    def rejects(label: str, raw: bytes, entry: dict | None = None) -> None:
        for mode in ("build", "verify"):
            try:
                gmgsi.decode_file(raw, entry or entry_for(raw), mode, geo)
            except gmgsi.RecipeError:
                continue
            raise SystemExit(f"selftest: {label} was not rejected ({mode})")

    def poke(index: int, value: float) -> list[float]:
        bad = list(grid)
        bad[index] = value
        return bad

    rejects("fractional value", build(poke(700, 101.5)))
    rejects("value 256", build(poke(1200, 256.0)))
    rejects("negative value", build(poke(5, -1.0)))
    rejects("_FillValue in grid", build(poke(NX * NY - 1, -9999.0)))
    rejects("NaN in grid", build(poke(333, float("nan"))))
    rejects("inf in grid", build(poke(334, float("inf"))))
    rejects("wrong padding", build(grid, pad=0.0))
    rejects("missing chunk", build(grid, drop_chunk=True))
    rejects("duplicate chunk", build(grid, dup_chunk=True))
    rejects("truncated chunk", build(grid, stored_cut=5))
    rejects("trailing bytes after deflate stream", build(grid, trailing=True))
    rejects("nonzero filter mask", build(grid, mask=1))
    rejects("unshuffled payload", build(grid, filters=[(1, "deflate", (5,))], shuffle=False))
    rejects("shuffle element size 2", build(grid, filters=[(2, "shuffle", (2,)), (1, "deflate", (5,))]))
    rejects("extra fletcher32", build(grid, filters=[(2, "shuffle", (4,)), (1, "deflate", (5,)), (3, "fletcher32", ())]))
    rejects("big-endian float", build(grid, datatype=F32_BE))
    rejects("float64 datatype", build(grid, datatype=F64))
    rejects("wrong long_name", build(grid, long_name="0-255 Albedo"))
    rejects("wrong _FillValue", build(grid, fill_attr=-1.0))
    rejects("scale_factor present", build(grid, scale_attr=True))
    rejects("wrong instrument (VIS product)", build(grid, instrument="GLOBCOMPVIS"))
    rejects("time differs from key", build(grid, time_text="2023-06-15T18:00:00"))
    rejects("shape differs", build(grid, shape=(1, NY, NX + 1)))
    rejects("missing data link", build(grid, target_name="data2"))
    rejects("size differs from pin", good, {**entry_for(good), "size": len(good) + 1})
    corrupt = bytearray(good)
    corrupt[corrupt.rfind(b"OHDR") + 12] ^= 0x55
    rejects("corrupted root object header", bytes(corrupt))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"TREE") + 5] ^= 0x07
    rejects("corrupted chunk B-tree", bytes(corrupt))

    base = bytes(expect)
    n = len(base)
    outage = bytes(0 if 300 <= i < 300 + n // 50 else v for i, v in enumerate(base))  # 2 % zero stripe
    runs = bytearray(base)
    for r in range(10, 14):
        runs[r * NX:(r + 1) * NX] = bytes([140]) * NX  # ~7.5 % constant rows
    for label, bad in (("constant grid", bytes([200]) * n),
                       ("few distinct values", bytes(v % 8 + 100 for v in base)),
                       ("dominant value", bytes([255]) * (n - 400) + base[:400]),
                       ("zero outage area", outage),
                       ("constant stripes", bytes(runs))):
        try:
            gmgsi.profile(bad, label)
        except gmgsi.RecipeError:
            continue
        raise SystemExit(f"selftest: {label} profile was not rejected")
    if not quiet:
        print("selftest=ok synthetic float32 shuffle+deflate multi-chunk HDF5 decode (build and verify paths) "
              "and rejection checks passed")


if __name__ == "__main__":
    main()
