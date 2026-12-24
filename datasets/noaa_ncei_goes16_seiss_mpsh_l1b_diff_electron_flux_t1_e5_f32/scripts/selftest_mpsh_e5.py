#!/usr/bin/env python3
"""Synthetic self-test for the MPS-HI DiffElectronFluxes[:,0,4] range-fetch and decode paths.

Builds small NetCDF4-like HDF5 files from scratch with the structures of the
real ops_seis-l1b-mpsh files, in both superblock variants (v0 like the
2018-2020 reprocessed files, v2 like the near-real-time files):
dense root links in a fractal heap indexed by name and creation-order v2
B-trees, dense root attributes, compact variable attributes, a rank-3
(86400, 5, 10) little-endian float32 variable split into 43 shuffle(4)+deflate
chunks of (2048, 5, 10) indexed by a version-1 chunk B-tree with 4-dimension
keys, a decoy variable with an identical layout, (5, 11) and (10, 24)
fixed-string label variables, and an (R, 2) float64 product_time variable.

All chunk data is written first and all metadata last, so the head/tail range
planner must escalate from a too-small tail to a sufficient one and then
request every chunk range separately.  The test emulates curl by slicing the
synthetic file, then checks that the build decoder (name and creation-order
link indexes) and the independent verifier return exactly element 4 of every
row, that fill/NaN/zero accounting and the day policy agree, and that
corrupted, missing or out-of-scope variants are rejected.
"""
from __future__ import annotations

import datetime as dt
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import mpsh_e5 as mx  # noqa: E402
import verify_mpsh_e5 as vx  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

N = mx.N_ROWS
F32 = mx.F32_TYPE
F32_BE = bytes([0x11, 0x21]) + F32[2:]
F64 = mx.F64_TYPE
STR1 = mx.STR1_TYPE
I32 = bytes.fromhex("100800000400000000002000")
DATE = "2022-03-01"
NAME = "ops_seis-l1b-mpsh_g16_d20220301_v0-0-0.nc"
_COMPRESSED: dict[tuple[bytes, int], bytes] = {}


def dataspace(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def alloc(self, size: int) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(b"\x00" * size)
        return addr

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data

    def add(self, data: bytes) -> int:
        addr = self.alloc(len(data))
        self.put(addr, data)
        return addr


def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def message(mtype: int, payload: bytes, with_order: bool) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), 0) + (b"\x00\x00" if with_order else b"") + payload


def ohdr(messages: list[tuple[int, bytes]], flags: int) -> bytes:
    body = b"".join(message(t, p, bool(flags & 0x04)) for t, p in messages)
    size_len = 1 << (flags & 0x03)
    return checksummed(b"OHDR" + bytes([2, flags]) + len(body).to_bytes(size_len, "little") + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(raw)), (), raw)


def int_attr(name: str, values: list[int]) -> bytes:
    return attribute(name, I32, (len(values),), struct.pack(f"<{len(values)}i", *values))


def f32_attr(name: str, values: list[float]) -> bytes:
    return attribute(name, F32, (len(values),), struct.pack(f"<{len(values)}f", *values))


def heap_header(id_len: int, max_managed: int, start: int, max_direct: int, root: int, n_objects: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = (b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, 0x02, max_managed)
            + struct.pack("<12Q", *fields) + struct.pack("<HQQHHQH", 4, start, max_direct, 32, 1, root, 0))
    return checksummed(body)


def direct_block(heap_addr: int, size: int, objects: bytes) -> bytes:
    head = b"FHDB" + bytes([0]) + struct.pack("<QI", heap_addr, 0)
    block = bytearray(head + b"\x00\x00\x00\x00" + objects)
    if len(block) > size:
        raise AssertionError("synthetic direct block overflow")
    block.extend(b"\x00" * (size - len(block)))
    block[len(head):len(head) + 4] = struct.pack("<I", lookup3(bytes(block)))
    return bytes(block)


def heap_id(offset: int, length: int, id_len: int) -> bytes:
    out = bytes([0]) + struct.pack("<I", offset) + struct.pack("<H", length)
    return out + b"\x00" * (id_len - len(out))


def bthd(btype: int, record_size: int, root: int, total: int) -> bytes:
    return checksummed(b"BTHD" + bytes([0, btype])
                       + struct.pack("<IHHBBQHQ", 512, record_size, 0, 100, 40, root, total, total))


def btlf(btype: int, records: list[bytes]) -> bytes:
    return checksummed(b"BTLF" + bytes([0, btype]) + b"".join(records))


def shuffle(data: bytes, element: int) -> bytes:
    return b"".join(data[lane::element] for lane in range(element))


def compress(piece: bytes, element: int) -> bytes:
    key = (piece, element)
    if key not in _COMPRESSED:
        _COMPRESSED[key] = zlib.compress(shuffle(piece, element), 1)
    return _COMPRESSED[key]


def synthetic_table(seed: int, n_fill: int, n_nan: int = 0) -> tuple[bytes, bytes]:
    """(86400, 5, 10) float32 table and its element-4 column: count x factor lattice, zeros, fill rows."""
    base = [float(struct.unpack("<f", struct.pack("<f", ((r * 3 + e * 5 + seed) % 23) * (0.5 + e)))[0])
            for r in range(mx.CHUNK_ROWS) for e in range(mx.ROW_ELEMS)]
    block = struct.pack(f"<{len(base)}f", *base)
    fill_rows = {(k * 37 + 1000) % N for k in range(n_fill)}
    nan_rows = {(k * 53 + 7) % N for k in range(n_nan)} - fill_rows
    table = bytearray()
    for k in range(mx.N_CHUNKS):
        chunk = bytearray(block)
        for r in range(mx.CHUNK_ROWS):
            i = k * mx.CHUNK_ROWS + r
            if i >= N:
                break
            if i in fill_rows:
                struct.pack_into("<50I", chunk, r * 200, *([mx.FILL_WORD] * 50))
                continue
            count = 0 if i % 997 == 0 else 20 + (i * 7919 + seed * 31) % 1201
            struct.pack_into("<f", chunk, (r * 50 + mx.COLUMN) * 4, count * 1.0416667)
            if i in nan_rows:
                struct.pack_into("<I", chunk, (r * 50 + mx.COLUMN) * 4, 0x7FC00000)
        table += chunk
    table = bytes(table[:N * 200])
    column = memoryview(table).cast("I")[mx.COLUMN::mx.ROW_ELEMS].tobytes()
    return table, column


def synthetic_time(date: str, rows: int = 2880, shift: float = 0.0) -> bytes:
    day0 = (dt.datetime.fromisoformat(date) - mx.EPOCH).total_seconds() + shift
    values = []
    for i in range(rows):
        values += [day0 + 30 * i, day0 + 30 * i + 29.999]
    return struct.pack(f"<{2 * rows}d", *values)


def band_labels(swap: bool = False) -> bytes:
    names = [f"ElectronEnergyBand-{i}" for i in range(1, 11)]
    if swap:
        names[3], names[4] = names[4], names[3]
    return b"".join(n.encode().ljust(24, b"\x00") for n in names)


def tel_labels() -> bytes:
    return b"".join(f"Telescope-{i}".encode() for i in range(1, 6))


def build(*, table: bytes, decoy: bytes, time: bytes, superblock: int = 2, date: str = DATE,
          filename: str = NAME, license_attr: str = mx.LICENSE_ATTR, platform: str = "G16",
          flux_type: bytes = F32, flux_shuffle: int = 4, stored_cut: int = 0, drop_chunk: bool = False,
          drop_flux: bool = False, bands: bytes | None = None, fill_attr: float = mx.FILL_VALUE,
          coords: list[int] | None = None, no_coords: bool = False) -> tuple[bytes, int]:
    """Return (file bytes, offset where the metadata region starts)."""
    w = Writer()
    sb = w.alloc(96 if superblock == 0 else 48)
    bands = band_labels() if bands is None else bands
    flux_attrs = [string_attr("units", mx.UNITS), string_attr("long_name", mx.LONG_NAME),
                  f32_attr("_FillValue", [fill_attr]), f32_attr("valid_range", mx.VALID_RANGE),
                  int_attr("_Netcdf4Coordinates", coords or mx.COORDS["DiffElectronFluxes"])]
    if no_coords:  # some upstream files (e.g. 2020-12-26) omit this optional netCDF-C hint
        flux_attrs = flux_attrs[:-1]
    tel_attrs = [] if no_coords else [int_attr("_Netcdf4Coordinates", [0, 6])]
    band_attrs = [] if no_coords else [int_attr("_Netcdf4Coordinates", [1, 7])]
    t_rows = len(time) // 16
    # name -> (data, datatype, shape, element, chunk_rows, attrs, shuffle, cut, drop)
    specs = {
        "DiffElectronUncertainties": (decoy, F32, (N, 5, 10), 4, 2048, flux_attrs, 4, 0, False),
        "direction_label": (tel_labels(), STR1, (5, 11), 1, 5, tel_attrs, 1, 0, False),
        "energy_electron_label": (bands, STR1, (10, 24), 1, 10, band_attrs, 1, 0, False),
        "product_time": (time, F64, (t_rows, 2), 8, 256, [string_attr("units", "seconds since 2000-01-01 12:00:00")],
                         8, 0, False),
    }
    if not drop_flux:
        specs["DiffElectronFluxes"] = (table, flux_type, (N, 5, 10), 4, 2048, flux_attrs, flux_shuffle,
                                       stored_cut, drop_chunk)
    keys_by_name = {}
    for name, (data, _dt, shape, element, chunk_rows, _a, shuf, cut, drop) in specs.items():
        row_bytes = element
        for dim in shape[1:]:
            row_bytes *= dim
        n_chunks = (shape[0] + chunk_rows - 1) // chunk_rows
        keys = []
        for k in range(n_chunks):
            piece = data[k * chunk_rows * row_bytes:(k + 1) * chunk_rows * row_bytes]
            piece = piece + b"\x00" * (chunk_rows * row_bytes - len(piece))
            stored = compress(piece, shuf)
            if cut and k == n_chunks - 1:
                stored = stored[:-cut]
            if drop and k == 7:
                continue
            offsets = (k * chunk_rows,) + (0,) * len(shape)
            keys.append((struct.pack(f"<II{len(offsets)}Q", len(stored), 0, *offsets), w.add(stored)))
        keys_by_name[name] = (keys, n_chunks)
    while len(w.buf) % 8:
        w.buf.append(0)
    meta_start = len(w.buf)

    targets = {}
    for name, (data, datatype, shape, element, chunk_rows, attrs, shuf, _cut, _drop) in specs.items():
        keys, n_chunks = keys_by_name[name]
        final = (n_chunks * chunk_rows,) + tuple(shape[1:]) + (element,)
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), UNDEF, UNDEF)
        for key, addr in keys:
            body += key + struct.pack("<Q", addr)
        tree = w.add(body + struct.pack(f"<II{len(final)}Q", 0, 0, *final))
        dims = (chunk_rows,) + tuple(shape[1:]) + (element,)
        layout = bytes([3, 2, len(dims)]) + struct.pack("<Q", tree) + struct.pack(f"<{len(dims)}I", *dims)
        pipeline = bytes([2, 2]) + struct.pack("<HHHI", 2, 1, 1, shuf) + struct.pack("<HHHI", 1, 1, 1, 7)
        msgs = [(0x01, dataspace(shape)), (0x03, datatype), (0x0B, pipeline), (0x08, layout)]
        msgs += [(0x0C, a) for a in attrs]
        targets[name] = w.add(ohdr(msgs, 0x01))
    names = list(targets)

    heap_addr = w.alloc(146)
    block_size = 1024
    block_addr = w.alloc(block_size)
    objects = b""
    position = 21
    ids = {}
    for order, name in enumerate(names):
        raw_name = name.encode()
        payload = bytes([1, 0x04]) + struct.pack("<Q", order) + bytes([len(raw_name)]) + raw_name + struct.pack("<Q", targets[name])
        ids[name] = heap_id(position, len(payload), 7)
        objects += payload
        position += len(payload)
    w.put(block_addr, direct_block(heap_addr, block_size, objects))
    w.put(heap_addr, heap_header(7, 1024, block_size, 4096, block_addr, len(names)))
    name_records = sorted(struct.pack("<I", lookup3(n.encode())) + ids[n] for n in names)
    name_bt = w.add(bthd(5, 11, w.add(btlf(5, name_records)), len(names)))
    order_bt = w.add(bthd(6, 15, w.add(btlf(6, [struct.pack("<Q", i) + ids[n] for i, n in enumerate(names)])), len(names)))

    globals_ = [string_attr("dataset_name", filename), string_attr("platform_ID", platform),
                string_attr("orbital_slot", "GOES-East"), string_attr("license", license_attr),
                string_attr("time_coverage_start", f"{date}T00:00:00.000Z"),
                string_attr("title", mx.TITLE),
                string_attr("institution", "DOC/NOAA/NESDIS> U.S. Department of Commerce")]
    a_heap = w.alloc(146)
    a_block = w.alloc(2048)
    a_objects = b""
    a_records = []
    position = 21
    for order, payload in enumerate(globals_):
        attr_name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
        a_records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order, lookup3(attr_name)))
        a_objects += payload
        position += len(payload)
    w.put(a_block, direct_block(a_heap, 2048, a_objects))
    w.put(a_heap, heap_header(8, 4096, 2048, 65536, a_block, len(globals_)))
    a_bt = w.add(bthd(8, 17, w.add(btlf(8, a_records)), len(globals_)))

    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names), heap_addr, name_bt, order_bt)
    attr_info = bytes([0, 0]) + struct.pack("<QQ", a_heap, a_bt)
    root = w.add(ohdr([(0x02, link_info), (0x0A, b"\x00\x00"), (0x15, attr_info)], 0x05))
    if superblock == 0:
        w.put(sb, b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
              + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16)
    else:
        w.put(sb, checksummed(b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, len(w.buf), root)))
    return bytes(w.buf), meta_start


def emulate_download(raw: bytes, meta_start: int, directory: Path, row: dict) -> list[str]:
    """Run the planner against a synthetic file, serving byte ranges like curl would."""
    tiers = ((4096, 2048), (4096, len(raw) - meta_start + 64))
    stages = []
    for _ in range(6):
        requests, stage = mx.day_requests(directory, row, tiers)
        stages.append(stage)
        if not requests:
            return stages
        for name, start, length in requests:
            (directory / name).write_bytes(raw[start:start + length])
    raise SystemExit("selftest: planner did not converge")


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, mx.RecipeError, struct.error, KeyError, IndexError, ValueError, zlib.error, SystemExit):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main() -> None:
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    table, column = synthetic_table(1, 300, 3)
    decoy, decoy_col = synthetic_table(2, 0)
    time = synthetic_time(DATE)
    kw = {"table": table, "decoy": decoy, "time": time}
    if mx.unshuffle(shuffle(table[:mx.CHUNK_BYTES], 4), 4) != table[:mx.CHUNK_BYTES]:
        raise SystemExit("selftest: unshuffle is not the inverse of shuffle at element size 4")
    if column == decoy_col:
        raise SystemExit("selftest: decoy is not distinguishable")
    if mx.FILL_VALUE != struct.unpack("<f", struct.pack("<f", -9.999999848243207e+30))[0]:
        raise SystemExit("selftest: fill constant")

    work = Path(tempfile.mkdtemp(prefix="selftest_mpsh_e5_"))
    try:
        for superblock in (0, 2):
            raw, meta_start = build(**kw, superblock=superblock)
            row = {"date": DATE, "filename": NAME, "size": len(raw), "mtime": ""}
            directory = work / f"sb{superblock}"
            directory.mkdir()
            stages = emulate_download(raw, meta_start, directory, row)
            if stages[:3] != ["metadata_tier0", "metadata_tier1", "chunks"] or stages[-1] != "complete":
                raise SystemExit(f"selftest: unexpected planner stages {stages}")
            fetched = sum(p.stat().st_size for p in directory.iterdir())
            if fetched >= len(raw):
                raise SystemExit("selftest: range plan fetched the whole file")
            for index in ("name", "creation_order"):
                payload, meta = mx.decode_day(directory, row, index)
                if payload != column:
                    raise SystemExit(f"selftest: build decode differs (superblock {superblock}, {index})")
                if meta["superblock_version"] != superblock or meta["product_granules"] != 2880:
                    raise SystemExit("selftest: metadata checks not exercised")
            image, spans = vx.assemble(directory, len(raw))
            if vx.decode(image, spans, NAME, DATE) != column:
                raise SystemExit(f"selftest: verify decode differs (superblock {superblock})")
            # whole-file image decodes identically
            if mx.decode_image(raw, [(0, len(raw))], NAME, DATE)[0] != column:
                raise SystemExit("selftest: whole-file decode differs")
            if superblock == 2:
                # a missing chunk piece must be detected, not read as zeros
                piece = sorted(directory.glob("r_*.bin"), key=lambda p: -p.stat().st_size)[0]
                saved = piece.read_bytes()
                piece.unlink()
                expect_failure("missing chunk piece", lambda: mx.decode_day(directory, row))
                expect_failure("verify missing chunk piece",
                               lambda: vx.decode(*vx.assemble(directory, len(raw)), NAME, DATE))
                corrupt = bytearray(saved)
                corrupt[len(corrupt) // 2] ^= 0x41
                piece.write_bytes(bytes(corrupt))
                expect_failure("corrupted chunk piece", lambda: mx.decode_day(directory, row))
                expect_failure("verify corrupted chunk piece",
                               lambda: vx.decode(*vx.assemble(directory, len(raw)), NAME, DATE))
                piece.write_bytes(saved[:-1])
                expect_failure("short chunk piece", lambda: mx.decode_day(directory, row))
                piece.write_bytes(saved)
                # a .part with a wrong Content-Range header is discarded, a correct one promoted
                head = directory / "head_4096.bin"
                head.rename(directory / "head_4096.bin.part")
                (directory / "head_4096.hdr").write_text(f"HTTP/1.1 206\r\nContent-Range: bytes 0-4095/{len(raw) + 1}\r\n")
                mx.promote_parts(directory, row)
                if head.exists() or (directory / "head_4096.bin.part").exists():
                    raise SystemExit("selftest: head piece with wrong total size was promoted")
                head.write_bytes(raw[:4096])
                head.rename(directory / "head_4096.bin.part")
                (directory / "head_4096.hdr").write_text(f"HTTP/1.1 206\r\nContent-Range: bytes 0-4095/{len(raw)}\r\n")
                mx.promote_parts(directory, row)
                if not head.exists():
                    raise SystemExit("selftest: valid head piece was not promoted")
                # metadata that never fits the tiers is fatal
                tiny = work / "tiny"
                tiny.mkdir()
                expect_failure("unresolvable metadata", lambda: [
                    [(tiny / n).write_bytes(raw[s:s + ln]) for n, s, ln in mx.day_requests(tiny, row, ((4096, 1024),))[0]],
                    mx.day_requests(tiny, row, ((4096, 1024),))])

        prof = mx.profile(column)
        cls = vx.classify(column)
        if (prof["fill_count"], prof["nan_count"]) != (300, 3) or (cls["fill"], cls["nan"]) != (300, 3):
            raise SystemExit(f"selftest: fill/NaN accounting wrong {prof}")
        if (prof["zero_count"], prof["negative_count"], prof["distinct_valid"], prof["min"], prof["max"]) != (
                cls["zero"], cls["neg"], cls["distinct"], cls["min"], cls["max"]) or prof["zero_count"] == 0:
            raise SystemExit("selftest: build/verify profiles disagree")
        if not mx.day_is_kept(prof)[0] or not vx.kept(cls):
            raise SystemExit("selftest: normal day rejected")
        fill_word = struct.pack("<I", mx.FILL_WORD)
        heavy = fill_word * (N // 10 + 1) + column[4 * (N // 10 + 1):]
        if mx.day_is_kept(mx.profile(heavy))[0] or vx.kept(vx.classify(heavy)):
            raise SystemExit("selftest: fill-heavy day kept")
        flat = struct.pack("<2f", 100.0, 104.16667) * (N // 2)
        if mx.day_is_kept(mx.profile(flat))[0] or vx.kept(vx.classify(flat)):
            raise SystemExit("selftest: near-constant day kept")
        expect_failure("infinite value", lambda: mx.profile(struct.pack("<I", 0x7F800000) + column[4:]))

        good, _m = build(**kw)
        whole = [(0, len(good))]

        def dec(raw: bytes, filename: str = NAME, date: str = DATE):
            return mx.decode_image(raw, [(0, len(raw))], filename, date)

        def vdec(raw: bytes, filename: str = NAME, date: str = DATE):
            return vx.decode(raw, [(0, len(raw))], filename, date)

        if dec(good)[0] != column or vx.decode(good, whole, NAME, DATE) != column:
            raise SystemExit("selftest: good file decode differs")
        partial = build(**{**kw, "time": synthetic_time(DATE, rows=1179)})[0]
        if dec(partial)[0] != column:
            raise SystemExit("selftest: partial-day decode differs")
        expect_failure("wrong date", lambda: dec(good, date="2022-03-02"))
        expect_failure("verify wrong date", lambda: vdec(good, date="2022-03-02"))
        expect_failure("wrong filename", lambda: dec(good, filename=NAME.replace("0301", "0302")))
        expect_failure("wrong license", lambda: dec(build(**kw, license_attr="x")[0]))
        expect_failure("GOES-18 platform", lambda: dec(build(**kw, platform="G18")[0]))
        expect_failure("verify GOES-18 platform", lambda: vdec(build(**kw, platform="G18")[0]))
        expect_failure("big-endian float32", lambda: dec(build(**kw, flux_type=F32_BE)[0]))
        expect_failure("verify big-endian float32", lambda: vdec(build(**kw, flux_type=F32_BE)[0]))
        expect_failure("shuffle element 2", lambda: dec(build(**kw, flux_shuffle=2)[0]))
        expect_failure("verify shuffle element 2", lambda: vdec(build(**kw, flux_shuffle=2)[0]))
        expect_failure("truncated chunk", lambda: dec(build(**kw, stored_cut=9)[0]))
        expect_failure("verify truncated chunk", lambda: vdec(build(**kw, stored_cut=9)[0]))
        expect_failure("missing chunk", lambda: dec(build(**kw, drop_chunk=True)[0]))
        expect_failure("verify missing chunk", lambda: vdec(build(**kw, drop_chunk=True)[0]))
        expect_failure("missing DiffElectronFluxes", lambda: dec(build(**kw, drop_flux=True)[0]))
        expect_failure("verify missing DiffElectronFluxes", lambda: vdec(build(**kw, drop_flux=True)[0]))
        expect_failure("wrong _FillValue", lambda: dec(build(**kw, fill_attr=-999.0)[0]))
        expect_failure("verify wrong _FillValue", lambda: vdec(build(**kw, fill_attr=-999.0)[0]))
        expect_failure("swapped band labels", lambda: dec(build(**kw, bands=band_labels(swap=True))[0]))
        expect_failure("verify swapped band labels", lambda: vdec(build(**kw, bands=band_labels(swap=True))[0]))
        expect_failure("swapped dimension order", lambda: dec(build(**kw, coords=[3, 1, 0])[0]))
        expect_failure("verify swapped dimension order", lambda: vdec(build(**kw, coords=[3, 1, 0])[0]))
        bare = build(**kw, no_coords=True)[0]
        payload_bare, _meta_bare = dec(bare)
        if payload_bare != column or vdec(bare) != column:
            raise SystemExit("selftest: file without _Netcdf4Coordinates not decoded byte-exactly")
        backwards = struct.pack(f"<{2 * 2880}d", *reversed(struct.unpack(f"<{2 * 2880}d", time)))
        expect_failure("decreasing product_time", lambda: dec(build(**{**kw, "time": backwards})[0]))
        tv = list(struct.unpack(f"<{2 * 2880}d", time))
        dup_vals = tv[:2 * 2147] + [tv[2 * 2147], tv[2 * 2147] + 20.0] + tv[2 * 2147:]
        dup = struct.pack(f"<{len(dup_vals)}d", *dup_vals)
        payload_dup, meta_dup = dec(build(**{**kw, "time": dup})[0])
        if payload_dup != column or meta_dup["product_granules"] != 2880:
            raise SystemExit("selftest: repeated product_time granule (2881 rows) not accepted")
        expect_failure("product_time outside day", lambda: dec(
            build(**{**kw, "time": synthetic_time(DATE, shift=86400.0)})[0]))
        for marker in (b"FHDB", b"FRHP", b"BTHD", b"BTLF", b"TREE", b"OHDR"):
            corrupt = bytearray(good)
            pos = corrupt.rfind(marker) + (5 if marker == b"TREE" else 9)
            corrupt[pos] ^= 0x55
            for index in ("name", "creation_order"):
                expect_failure(f"corrupted {marker.decode()} ({index})",
                               lambda c=bytes(corrupt), i=index: mx.decode_image(c, [(0, len(c))], NAME, DATE, i))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("selftest=ok synthetic MPS-HI HDF5 (superblock v0+v2) range planning, element-4 extraction, "
          "fill/NaN policy and rejection checks passed")


if __name__ == "__main__":
    main()
