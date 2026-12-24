#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the ds004973 SNIRF decode path and drop rule.

Writes tiny SNIRF-like HDF5 files byte by byte in the layout the upstream
(MATLAB-style) writer uses: superblock v0, v1 object headers (one with a
continuation block), symbol-table groups (data1 behind a two-level group
B-tree), every numeric dataset chunked with a v1 raw-data chunk B-tree and no
filter, formatVersion stored as the double 1.0, measurementList fields as
(1,) doubles, a (T, 16) dataTimeSeries, a 50 Hz time vector, probe
wavelengths and ignored aux/metaDataTags groups. The real read_layout must
recover the matrix bit for bit from a single-chunk file, from a multi-chunk
grid with partial edge chunks, and from a contiguous layout; it must reject
every corrupted variant. channel_major and verify's row-wise transposition
must agree, and payload_stats must keep the base file and drop NaN, constant,
railed and low-distinct channels.
"""

from __future__ import annotations

import hashlib
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import ds004973_fnirs as S  # noqa: E402
import verify_fnirs as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
FIXED_STR = bytes.fromhex("1300000005000000")
C = S.CHANNELS
T = 50


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def add(self, data: bytes, align: int = 8) -> int:
        self.buf += b"\0" * (-len(self.buf) % align)
        address = len(self.buf)
        self.buf += data
        return address


def message(kind: int, payload: bytes) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", kind, len(payload), 0) + payload


def object_header(w: Writer, messages: list[tuple[int, bytes]], split: int | None = None) -> int:
    if split is None:
        body = b"".join(message(k, p) for k, p in messages)
        return w.add(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
    tail = b"".join(message(k, p) for k, p in messages[split:])
    tail_address = w.add(tail)
    head = b"".join(message(k, p) for k, p in messages[:split])
    head += message(H.MSG_CONTINUATION, struct.pack("<QQ", tail_address, len(tail)))
    return w.add(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)


def local_heap(w: Writer, names: list[str]) -> tuple[int, dict[str, int]]:
    data = bytearray(8)
    offsets = {}
    for name in names:
        offsets[name] = len(data)
        data += pad8(name.encode() + b"\0")
    data_address = w.add(bytes(data))
    return w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address)), offsets


def group(w: Writer, entries: list[tuple[str, int]], two_level: bool = False) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])

    def leaf(chunk: list[tuple[str, int]]) -> int:
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, address in chunk:
            body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
        child = w.add(bytes(body))
        node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
        return w.add(node + struct.pack("<QQQ", 0, child, offsets[chunk[-1][0]]))

    if not two_level:
        return leaf(entries), heap
    half = len(entries) // 2
    left, right = leaf(entries[:half]), leaf(entries[half:])
    node = b"TREE" + bytes([0, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF)
    node += struct.pack("<QQQQQ", 0, left, offsets[entries[half - 1][0]], right, offsets[entries[-1][0]])
    return w.add(node), heap


def group_header(w: Writer, entries: list[tuple[str, int]], two_level: bool = False) -> int:
    btree, heap = group(w, entries, two_level)
    return object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))])


def space(dims: tuple[int, ...]) -> bytes:
    return struct.pack("<BBBB4x" + "Q" * len(dims), 1, len(dims), 0, 0, *dims)


def chunked(w: Writer, values: list[float], dims: tuple[int, ...], chunk: tuple[int, ...] | None = None,
            dtype: bytes = H.H5T_IEEE_F64LE, extra: list[tuple[int, bytes]] = (), stored_delta: int = 0,
            split: int | None = None) -> int:
    """Chunked unfiltered float64 dataset (row-major values) with a one-level chunk B-tree."""
    chunk = tuple(dims) if chunk is None else tuple(chunk)
    rows, cols = (dims[0], 1) if len(dims) == 1 else dims
    cr, cc = (chunk[0], 1) if len(chunk) == 1 else chunk
    code = "f" if dtype == F32LE else "d"
    elem = 4 if dtype == F32LE else 8
    entries = []
    for r0 in range(0, rows, cr):
        for c0 in range(0, cols, cc):
            block = []
            for r in range(cr):
                for c in range(cc):
                    rr, ccc = r0 + r, c0 + c
                    block.append(values[rr * cols + ccc] if rr < rows and ccc < cols else 0.0)
            data = struct.pack(f"<{len(block)}{code}", *block)
            address = w.add(data, align=4)  # upstream chunks sit at 4-byte, not 8-byte, alignment
            offs = (r0, c0, 0) if len(dims) == 2 else (r0, 0)
            entries.append((len(data) + stored_delta, offs, address))
    rank = len(dims)
    node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF))
    for stored, offs, address in entries:
        node += struct.pack("<II" + "Q" * (rank + 1), stored, 0, *offs) + struct.pack("<Q", address)
    node += struct.pack("<II" + "Q" * (rank + 1), 0, 0, *dims, 0)
    btree = w.add(bytes(node))
    layout = struct.pack("<BBBQ", 3, 2, rank + 1, btree) + struct.pack("<" + "I" * (rank + 1), *chunk, elem)
    msgs = [(H.MSG_DATASPACE, space(dims)), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout)] + list(extra)
    return object_header(w, msgs, split=split)


def contiguous(w: Writer, values: list[float], dims: tuple[int, ...]) -> int:
    raw = struct.pack(f"<{len(values)}d", *values)
    address = w.add(raw)
    layout = struct.pack("<BBQQ", 3, 1, address, len(raw))
    return object_header(w, [(H.MSG_DATASPACE, space(dims)), (H.MSG_DATATYPE, H.H5T_IEEE_F64LE),
                             (H.MSG_LAYOUT, layout)])


def synthetic_matrix() -> list[float]:
    """Row-major (T, 16) amplitudes on a ~2^-16 V lattice with small value-dependent drift."""
    rng = random.Random(4973)
    levels = [rng.randrange(400, 2100) for _ in range(C)]
    out = []
    for _ in range(T):
        for c in range(C):
            levels[c] += rng.choice((-2, -1, 0, 1, 2))
            k = levels[c]
            out.append(k * (1.5258789e-5 - 2e-11 * k) + 3e-9)
    return out


def make_file(mutate: str = "") -> tuple[bytes, list[float]]:
    values = synthetic_matrix()
    w = Writer()
    channels = C + 1 if mutate == "channels" else C
    data_values = values + [0.01] * T if mutate == "channels" else values
    extra = []
    if mutate == "filters":
        deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
        extra.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
    if mutate == "contiguous":
        dts = contiguous(w, values, (T, C))
    elif mutate == "multichunk":
        dts = chunked(w, values, (T, C), chunk=(16, 6), split=2)
    else:
        dts = chunked(w, data_values, (T, channels), dtype=F32LE if mutate == "f32_dtype" else H.H5T_IEEE_F64LE,
                      extra=extra, stored_delta=-8 if mutate == "stored_bytes" else 0, split=2)
    times = [0.02 * i for i in range(T)]
    if mutate == "time_gap":
        times[30] += 0.5
    time = chunked(w, times, (T,))
    table = [list(row) for row in S.CHANNEL_TABLE]
    if mutate == "datatype2":
        table[3][3] = 99.0
    if mutate == "swap_order":
        table[1], table[2] = table[2], table[1]
    entries = [("dataTimeSeries", dts), ("time", time)]
    count = C - 1 if mutate == "missing_ml" else C
    for number in range(1, count + 1):
        fields = [(name, chunked(w, [value], (1,))) for name, value in zip(S.ML_FIELDS, table[number - 1])]
        fields += [("detectorGain", chunked(w, [0.0], (1,))), ("sourcePower", chunked(w, [0.0], (1,)))]
        entries.append((f"measurementList{number}", group_header(w, fields)))
    data1 = group_header(w, entries, two_level=True)
    wl = [757.0, 850.0] if mutate == "wavelengths" else list(S.WAVELENGTHS)
    probe = group_header(w, [("wavelengths", chunked(w, wl, (2,))),
                             ("sourcePos2D", chunked(w, [float(i) for i in range(16)], (8, 2)))])
    name_addr = w.add(b"aux1\0")
    aux_name = object_header(w, [(H.MSG_DATASPACE, space((1,))), (H.MSG_DATATYPE, FIXED_STR),
                                 (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, name_addr, 5))])
    aux = group_header(w, [("dataTimeSeries", chunked(w, [float(i) for i in range(T)], (T,))), ("name", aux_name)])
    tags = group_header(w, [("TimeUnit", aux_name)])
    nirs_entries = [("data1", data1), ("probe", probe), ("metaDataTags", tags), ("aux1", aux)]
    if mutate == "data2":
        nirs_entries.append(("data2", group_header(w, [("time", time)])))
    nirs = group_header(w, nirs_entries)
    version = chunked(w, [2.0 if mutate == "format_version" else 1.0], (1,))
    root_btree, root_heap = group(w, [("formatVersion", version), ("nirs", nirs)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), values


def expect_layout_failure(label: str, payload: bytes) -> None:
    try:
        S.read_layout(payload, len(payload))
    except ValueError as exc:
        print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
        return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def expect_drop(label: str, sample: bytes) -> None:
    stats = S.payload_stats(sample, T)
    _, reasons = V.independent_stats(sample, T)
    if not stats["drop_reasons"] or not reasons:
        raise SystemExit(f"selftest FAILED: payload case {label!r} not dropped ({stats['drop_reasons']}, {reasons})")
    print(f"selftest drop_ok case={label} reason={stats['drop_reasons'][0]!r}")


def main() -> int:
    S.MIN_TIME_POINTS = 10
    S.MIN_DISTINCT_PER_CHANNEL = 5
    payload, values = make_file()
    expected = struct.pack(f"<{len(values)}d", *values)
    for case in ("", "multichunk", "contiguous"):
        blob = payload if case == "" else make_file(case)[0]
        layout = S.read_layout(blob, len(blob))
        if layout["matrix"] != expected or layout["time_points"] != T:
            raise SystemExit(f"selftest FAILED: matrix not recovered bit for bit (case={case or 'single_chunk'})")
        print(f"selftest decode_ok case={case or 'single_chunk'} shape=({T},{C}) bytes={len(expected)}")
    sample = S.channel_major(expected, T)
    if sample != V.transpose_rowwise(expected, T):
        raise SystemExit("selftest FAILED: channel_major disagrees with row-wise transposition")
    manual = b"".join(expected[(r * C + c) * 8 : (r * C + c) * 8 + 8] for c in range(C) for r in range(T))
    if sample != manual:
        raise SystemExit("selftest FAILED: channel-major order wrong")
    stats = S.payload_stats(sample, T)
    vstats, vreasons = V.independent_stats(sample, T)
    if stats["drop_reasons"] or vreasons:
        raise SystemExit(f"selftest FAILED: base sample dropped {stats['drop_reasons']} {vreasons}")
    for key, value in vstats.items():
        if stats[key] != value:
            raise SystemExit(f"selftest FAILED: stat {key} build={stats[key]!r} verify={value!r}")
    if stats["float32_exact_count"] != 0 or stats["nonfinite_count"] != 0:
        raise SystemExit(f"selftest FAILED: unexpected stats {stats}")
    print(f"selftest payload_ok distinct={stats['distinct_count']} f32_exact={stats['float32_exact_count']}")
    for case in ("filters", "f32_dtype", "channels", "stored_bytes", "time_gap", "datatype2", "swap_order",
                 "missing_ml", "wavelengths", "data2", "format_version"):
        expect_layout_failure(case, make_file(case)[0])
    expect_layout_failure("bad_eof", payload + b"\0" * 8)
    expect_layout_failure("bad_signature", b"\0" + payload[1:])

    def patched(positions, pattern: bytes) -> bytes:
        out = bytearray(sample)
        for i in positions:
            out[8 * i : 8 * i + 8] = pattern
        return bytes(out)

    expect_drop("nan", patched([7], struct.pack("<Q", 0x7FF8000000000000)))
    expect_drop("inf", patched([9], struct.pack("<d", float("inf"))))
    expect_drop("constant_channel", patched(range(2 * T, 3 * T), struct.pack("<d", 0.02)))
    expect_drop("railed_channel", patched(range(5 * T, 5 * T + T // 2 + 2), struct.pack("<d", 9.99)))
    three_levels = b"".join(struct.pack("<d", 0.01 * (1 + i % 3)) for i in range(T))
    expect_drop("low_distinct", sample[: T * 8] + three_levels + sample[2 * T * 8 :])
    with tempfile.TemporaryDirectory(prefix="ds004973_selftest_") as tmp:
        path = Path(tmp) / "x.snirf"
        path.write_bytes(payload)
        S.check_file(path, len(payload), hashlib.md5(payload).hexdigest())
        for label, size, md5 in (("size", len(payload) + 1, hashlib.md5(payload).hexdigest()),
                                 ("md5", len(payload), "0" * 32)):
            try:
                S.check_file(path, size, md5)
            except SystemExit:
                print(f"selftest check_file_reject_ok case={label}")
            else:
                raise SystemExit(f"selftest FAILED: check_file accepted bad {label}")
        truncated = payload[: len(payload) // 2]
        path.write_bytes(truncated)
        try:
            S.check_file(path, len(truncated), hashlib.md5(truncated).hexdigest())
        except SystemExit:
            print("selftest check_file_reject_ok case=truncated_eof")
        else:
            raise SystemExit("selftest FAILED: truncated HDF5 accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
