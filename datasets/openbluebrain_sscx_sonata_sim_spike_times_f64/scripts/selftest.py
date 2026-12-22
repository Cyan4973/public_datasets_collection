#!/usr/bin/env python3
"""Synthetic self-test of the SONATA spike-report decode path and value policy.

Writes tiny CoreNEURON-like spikes.h5 files byte by byte (superblock v0, v1
object headers, symbol-table groups root -> spikes -> S1nonbarrel_neurons with
the SONATA `sorting` H5T_ENUM attribute, contiguous F64LE `timestamps` with a
`units` string attribute and contiguous U64LE `node_ids`; the timestamps
header optionally split by a continuation block). read_spike_report must
return the stored timestamp bytes bit for bit, and must reject, with the right
kind, chunked and filtered layouts, sorting by_id/none, a second population, a
wrong population name, a length mismatch, units 's' and a float32 dtype. An
empty report must decode to count 0. The build and verify value policies must
agree on statistics and both reject NaN, decreasing, negative and off-lattice
values; the common-prefix report must find a known shared prefix.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sonata_h5 as H  # noqa: E402
import sonata_spikes as B  # noqa: E402
import verify_spikes as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
F64LE = H.H5T_IEEE_F64LE
U64LE = H.H5T_STD_U64LE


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


def object_header(w: Writer, messages, split=None) -> int:
    if split is None:
        body = b"".join(message(k, p) for k, p in messages)
        return w.add(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
    tail = b"".join(message(k, p) for k, p in messages[split:])
    tail_address = w.add(tail)
    head = b"".join(message(k, p) for k, p in messages[:split])
    head += message(H.MSG_CONTINUATION, struct.pack("<QQ", tail_address, len(tail)))
    return w.add(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)


def group(w: Writer, entries):
    entries = sorted(entries)
    data = bytearray(8)
    offsets = {}
    for name, _ in entries:
        offsets[name] = len(data)
        data += pad8(name.encode() + b"\0")
    data_address = w.add(bytes(data))
    heap = w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address))
    body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(entries)))
    for name, address in entries:
        body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
    child = w.add(bytes(body))
    node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
    btree = w.add(node + struct.pack("<QQQ", 0, child, offsets[entries[-1][0]]))
    return btree, heap


def group_header(w: Writer, entries, attrs=()) -> int:
    btree, heap = group(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))]
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs)


def attribute(name: str, dtype: bytes, data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])  # scalar
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def sorting_attr(value: int) -> bytes:
    base = bytes.fromhex("100000000100000000000800")  # u8 fixed-point
    dtype = bytes([0x18, 3, 0, 0]) + struct.pack("<I", 1) + base
    for name in ("none", "by_id", "by_time"):
        dtype += pad8(name.encode() + b"\0")
    dtype += bytes([0, 1, 2])
    return attribute("sorting", dtype, bytes([value]))


def units_attr(text: str) -> bytes:
    size = len(text) + 1
    dtype = bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)  # fixed-length NUL-terminated ASCII
    return attribute("units", dtype, text.encode() + b"\0")


def dataset(w: Writer, raw: bytes, n: int, dtype: bytes, attrs=(), split=None, chunked=False, filtered=False) -> int:
    address = w.add(raw) if raw else UNDEF
    dataspace = struct.pack("<BBBB4xQ", 1, 1, 0, 0, n)
    if chunked:
        layout = struct.pack("<BBBQII", 3, 2, 2, UNDEF, max(n, 1), 8)
    else:
        layout = struct.pack("<BBQQ", 3, 1, address, len(raw))
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout)]
    if filtered:
        deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
        msgs.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=split)


def synthetic_times(n: int, seed: int) -> list[float]:
    rng = random.Random(seed)
    t, acc, out = 0.0, 0.0, []
    for _ in range(n):
        if rng.random() > 0.3:
            t += rng.randint(1, 40)
        acc = t * 0.025 * (1 + 2e-15)  # lattice with a tiny multiplicative drift
        out.append(acc)
    return out


def make_file(values, mutate: str = "") -> bytes:
    n = len(values)
    ts_raw = struct.pack(f"<{n}d", *values)
    ids = [random.Random(7).randrange(0, 211712) for _ in range(n)]
    ids_n = n - 1 if mutate == "length_mismatch" else n
    ids_raw = struct.pack(f"<{ids_n}Q", *ids[:ids_n])
    w = Writer()
    dtype = F64LE
    if mutate == "f32":
        ts_raw, dtype = struct.pack(f"<{n}f", *values), F32LE
    ts = dataset(w, ts_raw, n, dtype, [units_attr("s" if mutate == "units" else "ms")], split=2,
                 chunked=mutate == "chunked", filtered=mutate == "filtered")
    node_ids = dataset(w, ids_raw, ids_n, U64LE)
    sort_value = {"by_id": 1, "none": 0}.get(mutate, 2)
    pop = group_header(w, [("node_ids", node_ids), ("timestamps", ts)], [sorting_attr(sort_value)])
    pops = [("S1nonbarrel_neurons" if mutate != "wrong_pop" else "POm", pop)]
    if mutate == "two_pops":
        pops.append(("VPM", group_header(w, [("node_ids", node_ids), ("timestamps", ts)], [sorting_attr(2)])))
    spikes = group_header(w, pops)
    root_btree, root_heap = group(w, [("spikes", spikes)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    buf = w.buf
    buf[0:8] = H.HDF5_SIGNATURE
    buf[8:16] = bytes([0, 0, 0, 0, 0, 8, 8, 0])
    struct.pack_into("<HHI", buf, 16, 4, 16, 0)
    struct.pack_into("<QQQQ", buf, 24, 0, UNDEF, len(buf), UNDEF)
    struct.pack_into("<QQII", buf, 56, 0, root, 1, 0)
    struct.pack_into("<QQ", buf, 80, root_btree, root_heap)
    return bytes(buf)


def expect_reject(raw: bytes, kind: str) -> None:
    try:
        H.read_spike_report(raw)
    except H.SpikeReportError as exc:
        assert exc.kind == kind, f"expected {kind}, got {exc.kind}: {exc}"
        return
    raise AssertionError(f"variant expected to be rejected as {kind} was accepted")


def expect_exit(func, *args) -> None:
    try:
        func(*args)
    except SystemExit:
        return
    raise AssertionError(f"{func.__name__} accepted an invalid input")


def main() -> int:
    values = synthetic_times(3000, 1)
    raw = make_file(values)
    report = H.read_spike_report(raw)
    assert report["count"] == 3000 and report["sorting"] == "by_time"
    assert report["timestamps"] == struct.pack("<3000d", *values), "timestamps not bit-exact"
    for mutate, kind in [("chunked", "layout"), ("filtered", "filtered"), ("by_id", "sorting"),
                         ("none", "sorting"), ("two_pops", "population"), ("wrong_pop", "population"),
                         ("length_mismatch", "length_mismatch"), ("units", "units"), ("f32", "datatype")]:
        expect_reject(make_file(values, mutate), kind)
    empty = H.read_spike_report(make_file([]))
    assert empty["count"] == 0 and empty["timestamps"] == b""
    try:
        H.read_spike_report(b"\x89HDX" + raw[4:])
        raise AssertionError("bad signature accepted")
    except ValueError:
        pass

    data = report["timestamps"]
    built = B.value_stats(data, "synthetic")
    checked = V.expected_stats(data, "synthetic")
    for key in ("value_count", "min", "max", "equal_adjacent_pairs", "distinct_values", "float32_exact"):
        assert built[key] == checked[key], f"build/verify disagree on {key}: {built[key]} vs {checked[key]}"
    assert abs(built["max_lattice_dev_steps"] - checked["max_lattice_dev_steps"]) <= 1e-12
    assert built["equal_adjacent_pairs"] > 0
    bad = {
        "nan": values[:10] + [float("nan")] + values[11:],
        "decreasing": values[:5] + [values[6], values[5]] + values[7:],
        "negative": [-0.025] + values[1:],
        "off_lattice": values[:20] + [values[20] + 0.0125] + values[21:],
        "beyond_tstop": values[:-1] + [6600.0],
    }
    for name, series in bad.items():
        blob = struct.pack(f"<{len(series)}d", *series)
        expect_exit(B.value_stats, blob, name)
        expect_exit(V.expected_stats, blob, name)

    other = values[:1200] + [v + 1000.0 for v in values[1200:]]
    arrays = {"a": struct.pack("<3000d", *values), "b": struct.pack("<3000d", *other),
              "c": struct.pack("<3000d", *synthetic_times(3000, 2))}
    lcp, summary = B.prefix_report(arrays)
    assert lcp["a"] == 1200 and lcp["b"] == 1200, lcp
    assert summary["files_sharing_first_n_values_with_another_file"] == 2, summary
    print("selftest OK: decode bit-exact, 9 reject kinds, empty report, policy agreement, prefix report")
    return 0


if __name__ == "__main__":
    sys.exit(main())
