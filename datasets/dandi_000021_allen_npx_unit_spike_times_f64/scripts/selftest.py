#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny Allen-NWB-like HDF5 file byte by byte: superblock v0, v1 object
headers (one with a continuation block), symbol-table groups (root behind a
two-level group B-tree), a contiguous unfiltered float64 ragged column
`units/spike_times` with its contiguous int64 `spike_times_index`, contiguous
int64 `units/id` and `units/peak_channel_id`, and an electrodes table
(`general/extracellular_ephys/electrodes/{id,probe_id}`) with two probes. The
file is exposed through a sparse BlockStore exactly as download.sh caches it.
The real `read_layout` and `select_blocks` code must reproduce every selected
unit's spike times bit for bit from exact byte ranges, report MissingBlock for
an absent block, and reject corrupted variants; `unit_stats` must reject
non-finite, out-of-window and decreasing spike times and count equal ones.
verify_spikes.py's independent selection must agree with select_blocks.
"""

from __future__ import annotations

import array
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import allen_spikes as A  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_spikes as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
U64LE = bytes.fromhex("10000000080000000000400000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
# Probe A: 7 units, probe B: 5 units (table order = probe, then depth).
COUNTS = [1500, 40, 2300, 1100, 900, 3000, 1200, 1800, 1000, 2500, 999, 1600]
PROBES = [701] * 7 + [702] * 5
BUDGET = 8 * 4000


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
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def contiguous_1d(w: Writer, raw: bytes, element: int, dtype: bytes, attrs: list[bytes],
                  split: int | None = None, chunked: bool = False, filtered: bool = False) -> int:
    n = len(raw) // element
    address = w.add(raw)
    dataspace = struct.pack("<BBBB4xQ", 1, 1, 0, 0, n)
    if chunked:
        layout = struct.pack("<BBBQII", 3, 2, 2, UNDEF, n, element)
    else:
        layout = struct.pack("<BBQQ", 3, 1, address, len(raw))
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout)]
    if filtered:
        deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
        msgs.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=split)


def synthetic_times(mutate: str) -> list[float]:
    rng = random.Random(21)
    values = []
    for unit, count in enumerate(COUNTS):
        t = rng.uniform(1.0, 30.0)
        unit_values = []
        for _ in range(count):
            t += rng.expovariate(1.0 / (9000.0 / count / 1.2))
            unit_values.append(t)
        if unit == 3:
            unit_values[10] = unit_values[9]  # one equal adjacent pair (sorter duplicate)
        values += unit_values
    if mutate == "decreasing":
        values[2000], values[2001] = values[2001], values[2000]  # unit row 2
    if mutate == "nan":
        values[3000] = float("nan")  # unit row 2
    if mutate == "negative":
        values[1500] = -0.5  # first spike of unit row 1
    if mutate == "beyond_window":
        values[1539] = 20000.0  # last spike of unit row 1
    return values


def make_file(mutate: str = "") -> tuple[bytes, dict[str, object]]:
    values = synthetic_times(mutate)
    index = []
    total = 0
    for count in COUNTS:
        total += count
        index.append(total)
    if mutate == "index_nonmonotone":
        index[2], index[3] = index[3], index[2]
    if mutate == "index_last":
        index[-1] -= 1
    unit_ids = [950000000 + 7 * i for i in range(len(COUNTS))]
    if mutate == "duplicate_unit_id":
        unit_ids[4] = unit_ids[3]
    electrodes = list(range(850000000, 850000040, 2))
    electrode_probe = [701] * 10 + [702] * 10
    peak = [electrodes[i] if PROBES[i] == 701 else electrodes[10 + i - 7] for i in range(len(COUNTS))]
    if mutate == "probe_interleaved":
        peak[2] = electrodes[15]
    if mutate == "unknown_channel":
        peak[1] = 123
    w = Writer()
    description = "wrong description" if mutate == "description" else A.SPIKE_TIMES_DESCRIPTION
    heap = GlobalHeap(w, ["VectorData", "VectorIndex", "ElementIdentifiers", "Units", "DynamicTable",
                          A.SPIKE_TIMES_DESCRIPTION, "wrong description", "NWBFile"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    if mutate == "f32_dtype":
        st = contiguous_1d(w, struct.pack(f"<{len(values)}f", *values), 4, F32LE,
                           [vstr("description", description)], split=2)
    else:
        st = contiguous_1d(w, struct.pack(f"<{len(values)}d", *values), 8, H.H5T_IEEE_F64LE,
                           [vstr("description", description), vstr("neurodata_type", "VectorData")],
                           split=2, chunked=mutate == "chunked", filtered=mutate == "filtered")
    idx = contiguous_1d(w, struct.pack(f"<{len(index)}q", *index), 8,
                        U64LE if mutate == "u64_index" else A.H5T_STD_I64LE,
                        [vstr("neurodata_type", "VectorIndex")])
    ids = contiguous_1d(w, struct.pack(f"<{len(unit_ids)}q", *unit_ids), 8, A.H5T_STD_I64LE,
                        [vstr("neurodata_type", "ElementIdentifiers")])
    pk = contiguous_1d(w, struct.pack(f"<{len(peak)}q", *peak), 8, A.H5T_STD_I64LE, [])
    units = group_header(w, [("id", ids), ("peak_channel_id", pk), ("spike_times", st),
                             ("spike_times_index", idx)], [vstr("neurodata_type", "Units")])
    eid = contiguous_1d(w, struct.pack(f"<{len(electrodes)}q", *electrodes), 8, A.H5T_STD_I64LE, [])
    epr = contiguous_1d(w, struct.pack(f"<{len(electrodes)}q", *electrode_probe), 8, A.H5T_STD_I64LE, [])
    etable = group_header(w, [("id", eid), ("probe_id", epr)], [vstr("neurodata_type", "DynamicTable")])
    ece = group_header(w, [("electrodes", etable)])
    general = group_header(w, [("extracellular_ephys", ece)])
    root_btree, root_heap = group(w, [("general", general), ("units", units)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                             (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), {"values": values, "index": index, "unit_ids": unit_ids}


def store_blocks(payload: bytes, directory: Path, block_size: int, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), block_size)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + block_size])


def decode(payload: bytes, root: Path) -> tuple[dict[str, object], list[dict[str, int]], dict[int, bytes]]:
    store = H.BlockStore(root / "meta", len(payload), 4096)
    layout = A.read_layout(H.H5File(store, len(payload)))
    blocks = A.select_blocks(layout["index"], layout["probe_runs"], 3, BUDGET)
    index = layout["index"]
    units: dict[int, bytes] = {}
    for block in blocks:
        start = layout["spike_times_address"] + 8 * block["spike_start"]
        end = layout["spike_times_address"] + 8 * block["spike_end"]
        data = payload[start:end]  # exactly what download.sh range-fetches
        for row in range(block["first_row"], block["last_row"] + 1):
            lo = index[row - 1] if row else 0
            raw = data[8 * (lo - block["spike_start"]) : 8 * (index[row] - block["spike_start"])]
            A.unit_stats(A.unit_values(raw))
            units[row] = raw
    return layout, blocks, units


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="allen_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", 4096)
        try:
            decode(payload, root)
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
            return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def main() -> int:
    payload, truth = make_file()
    values = truth["values"]
    with tempfile.TemporaryDirectory(prefix="allen_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", 4096, skip={0})
        try:
            A.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), 4096), len(payload)))
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: missing superblock block was not reported")
        store_blocks(payload, root / "meta", 4096)
        layout, blocks, units = decode(payload, root)
    if layout["probe_runs"] != [[701, 0, 7], [702, 7, 5]]:
        raise SystemExit(f"selftest FAILED: probe runs {layout['probe_runs']}")
    if layout["unit_ids"] != truth["unit_ids"] or layout["index"] != truth["index"]:
        raise SystemExit("selftest FAILED: unit ids or index")
    # Rule properties: whole units, inside one probe, within budget unless a single unit.
    for block in blocks:
        probe = next(r for r in layout["probe_runs"] if r[0] == block["probe_id"])
        if not probe[1] <= block["first_row"] <= block["last_row"] < probe[1] + probe[2]:
            raise SystemExit(f"selftest FAILED: block crosses probe boundary {block}")
        size = 8 * (block["spike_end"] - block["spike_start"])
        if size > BUDGET and block["first_row"] != block["last_row"]:
            raise SystemExit(f"selftest FAILED: block over budget {block}")
    expected_blocks = [(701, 1, 2), (701, 3, 4), (701, 5, 5), (702, 7, 8), (702, 9, 10), (702, 11, 11)]
    got = [(b["probe_id"], b["first_row"], b["last_row"]) for b in blocks]
    if got != expected_blocks:
        raise SystemExit(f"selftest FAILED: blocks {got} != {expected_blocks}")
    independent = V.independent_blocks(layout["index"], layout["probe_runs"], 3, BUDGET)
    if independent != [(b["probe_id"], b["first_row"], b["last_row"], b["spike_start"], b["spike_end"]) for b in blocks]:
        raise SystemExit("selftest FAILED: verify_spikes selection disagrees with select_blocks")
    bounds = [0] + truth["index"]
    for row, raw in units.items():
        expected = array.array("d", values[bounds[row] : bounds[row + 1]])
        if sys.byteorder != "little":
            expected.byteswap()
        if raw != expected.tobytes():
            raise SystemExit(f"selftest FAILED: unit row {row} decoded wrongly")
    stats = A.unit_stats(A.unit_values(units[3]))
    if stats["equal_adjacent_pairs"] != 1 or stats["min"] != values[bounds[3]]:
        raise SystemExit(f"selftest FAILED: unit stats {stats}")
    print(f"selftest decode_ok blocks={len(blocks)} units={len(units)} rows={sorted(units)}")
    for case in ("chunked", "filtered", "f32_dtype", "u64_index", "index_nonmonotone", "index_last",
                 "duplicate_unit_id", "probe_interleaved", "unknown_channel", "description",
                 "decreasing", "nan", "negative", "beyond_window"):
        bad, _ = make_file(case)
        expect_failure(case, bad)
    expect_failure("bad_eof", payload + b"\0" * 8)
    expect_failure("bad_signature", b"\0" + payload[1:])
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
