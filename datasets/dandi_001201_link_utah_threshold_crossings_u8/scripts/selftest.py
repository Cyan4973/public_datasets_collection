#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny LINK-NWB-like HDF5 file byte by byte: superblock v0, v1 object
headers (one with a continuation block), symbol-table groups (root behind a
two-level group B-tree), /analysis/ThresholdCrossings with its description and
neurodata_type attributes, a contiguous unfiltered float64 (T, 96) `data`
dataset with conversion/offset attributes, and a contiguous float64
`timestamps` dataset (one recording pause). The file is exposed through a
sparse BlockStore exactly as download.sh caches it. link_tc.read_layout must
locate both spans, link_tc.to_u8 and verify_tc.narrow_independent must narrow
the exact span to the expected bytes, MissingBlock must be reported for an
absent block, and every corrupted variant (layout, dtype, shape, description,
conversion, and each out-of-domain value: fraction, negative, -0.0, 256, NaN,
Inf, short timestamp step) must be rejected.
"""

from __future__ import annotations

import math
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import link_tc as L  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_tc as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
ROWS = 57
CH = L.CHANNELS
BLOCK = 4096


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def add(self, data: bytes) -> int:
        self.buf += b"\0" * (-len(self.buf) % 8)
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


def group_header(w: Writer, entries: list[tuple[str, int]], attrs: list[bytes] = ()) -> int:
    btree, heap = group(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))]
    msgs += [(H.MSG_ATTRIBUTE, attr) for attr in attrs]
    return object_header(w, msgs)


class GlobalHeap:
    def __init__(self, w: Writer, strings: list[str]) -> None:
        body = bytearray()
        self.index = {}
        for number, text in enumerate(dict.fromkeys(strings), 1):
            raw = text.encode()
            body += struct.pack("<HHIQ", number, 1, 0, len(raw)) + pad8(raw)
            self.index[text] = number
        body += struct.pack("<HHIQ", 0, 0, 0, 16)
        self.address = w.add(b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(body)) + bytes(body))

    def ref(self, text: str) -> bytes:
        return struct.pack("<IQI", len(text.encode()), self.address, self.index[text])


def attribute(name: str, dtype: bytes, data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])  # scalar
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def dataset(w: Writer, raw: bytes, dims: tuple[int, ...], element: int, dtype: bytes, attrs: list[bytes],
            split: int | None = None, chunked: bool = False, filtered: bool = False) -> int:
    address = w.add(raw)
    dataspace = struct.pack(f"<BBBB4x{len(dims)}Q", 1, len(dims), 0, 0, *dims)
    if chunked:
        layout = struct.pack(f"<BBBQ{len(dims) + 1}I", 3, 2, len(dims) + 1, UNDEF, *dims, element)
    else:
        layout = struct.pack("<BBQQ", 3, 1, address, len(raw))
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout)]
    if filtered:
        deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
        msgs.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=split)


def synthetic_counts() -> list[float]:
    rng = random.Random(1201)
    values = []
    for _ in range(ROWS):
        for c in range(CH):
            rate = 0.0 if c % 17 == 5 else (0.15 if c % 3 else 1.4)
            n = 0
            while rng.random() < rate / (1.0 + rate):
                n += 1
            values.append(float(n))
    values[7 * CH + 11] = 255.0  # the domain's upper edge is legal
    return values


def synthetic_times(mutate: str) -> list[float]:
    t, out = 4.772, []
    for i in range(ROWS):
        out.append(round(t, 3))
        t += 0.02 + (0.001 if i % 9 == 4 else 0.0) - (0.001 if i % 9 == 5 else 0.0)
        if i == 30:
            t += 3.5  # one recording pause
    if mutate == "short_step":
        out[40] = out[39] + 0.01
    return out


BAD_VALUES = {"fraction": 0.5, "negative": -1.0, "negzero": -0.0, "over255": 256.0,
              "nan": float("nan"), "inf": float("inf")}


def make_file(mutate: str = "") -> tuple[bytes, list[float]]:
    values = synthetic_counts()
    if mutate in BAD_VALUES:
        values[13 * CH + 40] = BAD_VALUES[mutate]
    times = synthetic_times(mutate)
    w = Writer()
    description = "wrong description" if mutate == "description" else L.TC_DESCRIPTION
    heap = GlobalHeap(w, ["ElectricalSeries", L.TC_DESCRIPTION, "wrong description", "volts",
                          "seconds", "core", "NWBFile"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    channels = CH - 1 if mutate == "channels95" else CH
    vals = values[: ROWS * channels]
    data_attrs = [vstr("unit", "volts"), f64("conversion", 2.0 if mutate == "conversion" else 1.0),
                  f64("offset", 0.0), f64("resolution", -1.0)]
    if mutate == "f32_dtype":
        data = dataset(w, struct.pack(f"<{len(vals)}f", *vals), (ROWS, channels), 4, F32LE, data_attrs, split=2)
    else:
        data = dataset(w, struct.pack(f"<{len(vals)}d", *vals), (ROWS, channels), 8, H.H5T_IEEE_F64LE,
                       data_attrs, split=2, chunked=mutate == "chunked", filtered=mutate == "filtered")
    ts = dataset(w, struct.pack(f"<{ROWS}d", *times), (ROWS,), 8, H.H5T_IEEE_F64LE,
                 [vstr("unit", "seconds")])
    tc = group_header(w, [("data", data), ("timestamps", ts)],
                      [vstr("description", description), vstr("namespace", "core"),
                       vstr("neurodata_type", "ElectricalSeries")])
    analysis = group_header(w, [("ThresholdCrossings", tc)])
    root_btree, root_heap = group(w, [("acquisition", analysis), ("analysis", analysis)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                             (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), values


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def decode(payload: bytes, root: Path) -> tuple[dict[str, int], bytes, bytes, int]:
    store = H.BlockStore(root / "meta", len(payload), BLOCK)
    layout = L.read_layout(H.H5File(store, len(payload)))
    raw = payload[layout["data_address"] : layout["data_address"] + layout["data_bytes"]]
    ts = payload[layout["timestamps_address"] : layout["timestamps_address"] + 8 * layout["rows"]]
    u8 = L.to_u8(raw)
    pauses, _, _ = L.timestamp_pauses(ts, layout["rows"])
    return layout, raw, u8, pauses


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="link_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta")
        try:
            decode(payload, root)
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
            return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def main() -> int:
    payload, values = make_file()
    expected = bytes(int(v) for v in values)
    with tempfile.TemporaryDirectory(prefix="link_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", skip={0})
        try:
            L.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload)))
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: missing superblock block was not reported")
        store_blocks(payload, root / "meta")
        layout, raw, u8, pauses = decode(payload, root)
        walked = V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload))
    if layout["rows"] != ROWS or layout["data_bytes"] != 8 * ROWS * CH or walked != layout:
        raise SystemExit(f"selftest FAILED: layout {layout} / verify walk {walked}")
    if u8 != expected or V.narrow_independent(raw) != expected:
        raise SystemExit("selftest FAILED: narrowed bytes differ from the synthetic counts")
    if pauses != 1 or V.pauses_independent(payload[layout["timestamps_address"]:
                                                   layout["timestamps_address"] + 8 * ROWS], ROWS)[0] != 1:
        raise SystemExit(f"selftest FAILED: pauses {pauses}")
    a, b = L.sample_stats(u8), V.stats_independent(u8)[0]
    if a != b or a["max"] != 255 or a["silent_channels"] != len([c for c in range(CH) if c % 17 == 5]):
        raise SystemExit(f"selftest FAILED: stats {a} vs {b}")
    print(f"selftest decode_ok rows={ROWS} values={len(u8)} max={a['max']} zero={a['zero_fraction']} pauses={pauses}")
    for case in ("chunked", "filtered", "f32_dtype", "channels95", "description", "conversion",
                 "short_step", *BAD_VALUES):
        bad, bad_values = make_file(case)
        expect_failure(case, bad)
        if case in BAD_VALUES:
            span = struct.pack(f"<{len(bad_values)}d", *bad_values)
            try:
                V.narrow_independent(span)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
            assert math.isnan(BAD_VALUES[case]) or bad_values[13 * CH + 40] == BAD_VALUES[case]
    expect_failure("bad_eof", payload + b"\0" * 8)
    expect_failure("bad_signature", b"\0" + payload[1:])
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
