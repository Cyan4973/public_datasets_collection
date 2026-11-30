#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny DANDI:000013-like NWB/HDF5 file byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), /acquisition/behavior (BehavioralTimeSeries)
holding a decoy theta_filt TimeSeries and theta_at_base with its description,
a contiguous unfiltered float64 `data` dataset (unit '(degree)', conversion
1.0, three canonical NaN dropouts) and a contiguous float64 `timestamps`
dataset (three 1 kHz trials separated by gaps). The file is exposed through a
sparse BlockStore exactly as download.sh caches it. whisker.read_layout and
verify_whisker.walk must locate the same spans, whisker.theta_stats and
verify_whisker.values_independent must agree, the timestamp classifiers must
agree on 3 trials, MissingBlock must be reported for an absent block, and
every corrupted variant (layout, filter, dtype, rank, description, unit,
conversion, behavior type, timestamp length, +-Inf, non-canonical NaN
payloads, out-of-range angle, non-increasing or irregular timestamps) must be
rejected.
"""

from __future__ import annotations

import math
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import verify_whisker as V  # noqa: E402
import whisker as W  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
TRIAL = 500
ROWS = 3 * TRIAL
BLOCK = 4096
NAN_AT = (100, 101, 902)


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


def synthetic_theta() -> list[float]:
    """A whisking-like angle trace: set point drift + 8-20 Hz oscillation + noise."""
    rng = random.Random(13)
    out = []
    for i in range(ROWS):
        ms = i % TRIAL
        out.append(10.0 + 15.0 * math.sin(2 * math.pi * 12.0 * ms / 1000.0) + 5.0 * math.sin(i / 300.0)
                   + rng.gauss(0.0, 0.3))
    out[TRIAL // 2] = 0.5  # float32-exact value: counted, not rejected
    return out


def synthetic_times(mutate: str) -> list[float]:
    out = []
    for trial in range(3):
        start = 0.0001 + trial * (TRIAL / 1000.0 + 1.25)
        out += [start + k * 0.001 for k in range(TRIAL)]
    if mutate == "ts_nonincreasing":
        out[700] = out[699]
    if mutate == "ts_irregular":
        for k in range(200, 260):
            out[k] = out[k - 1] + 0.002
        for k in range(260, TRIAL):
            out[k] = out[k - 1] + 0.001
    return out


BAD_BITS = {"pos_inf": 0x7FF0000000000000, "neg_inf": 0xFFF0000000000000,
            "nan_positive": 0x7FF8000000000000, "nan_payload": 0xFFF8000000000001,
            "out_of_range": struct.unpack("<Q", struct.pack("<d", 200.0))[0]}


def theta_bytes(values: list[float], mutate: str) -> bytes:
    raw = bytearray(struct.pack(f"<{len(values)}d", *values))
    for i in NAN_AT:
        raw[8 * i: 8 * i + 8] = struct.pack("<Q", W.NAN_BITS)
    if mutate in BAD_BITS:
        raw[8 * 777: 8 * 777 + 8] = struct.pack("<Q", BAD_BITS[mutate])
    return bytes(raw)


def make_file(mutate: str = "") -> tuple[bytes, bytes]:
    values = synthetic_theta()
    raw = theta_bytes(values, mutate)
    times = synthetic_times(mutate)
    w = Writer()
    heap = GlobalHeap(w, ["TimeSeries", "BehavioralTimeSeries", "ProcessingModule", W.THETA_DESCRIPTION,
                          "wrong description", "(degree)", "degree", "a.u.", "seconds", "core", "NWBFile",
                          "theta_at_base filtered with 6-60Hz bandpass", "no comments"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    i64 = lambda name, value: attribute(name, bytes.fromhex("1008000008000000000040000000000000"[:32]),  # noqa: E731
                                        struct.pack("<q", value))
    data_attrs = [vstr("unit", "degree" if mutate == "unit" else "(degree)"),
                  f64("conversion", 0.5 if mutate == "conversion" else 1.0), f64("resolution", -1.0)]
    if mutate == "f32_dtype":
        f32 = struct.pack(f"<{ROWS}f", *[v if v == v else 0.0 for v in struct.unpack(f"<{ROWS}d", raw)])
        data = dataset(w, f32, (ROWS,), 4, F32LE, data_attrs, split=2)
    elif mutate == "rank2":
        data = dataset(w, raw, (ROWS // 2, 2), 8, H.H5T_IEEE_F64LE, data_attrs, split=2)
    else:
        data = dataset(w, raw, (ROWS,), 8, H.H5T_IEEE_F64LE, data_attrs, split=2,
                       chunked=mutate == "chunked", filtered=mutate == "filtered")
    ts_rows = ROWS - 1 if mutate == "ts_length" else ROWS
    ts = dataset(w, struct.pack(f"<{ts_rows}d", *times[:ts_rows]), (ts_rows,), 8, H.H5T_IEEE_F64LE,
                 [vstr("unit", "seconds"), i64("interval", 1)])
    description = "wrong description" if mutate == "description" else W.THETA_DESCRIPTION
    theta = group_header(w, [("data", data), ("timestamps", ts)],
                         [vstr("comments", "no comments"), vstr("description", description),
                          vstr("namespace", "core"), vstr("neurodata_type", "TimeSeries")])
    decoy_data = dataset(w, struct.pack(f"<{ROWS}d", *([1.0] * ROWS)), (ROWS,), 8, H.H5T_IEEE_F64LE,
                         [vstr("unit", "a.u.")])
    decoy = group_header(w, [("data", decoy_data), ("timestamps", ts)],
                         [vstr("description", "theta_at_base filtered with 6-60Hz bandpass"),
                          vstr("neurodata_type", "TimeSeries")])
    behavior_type = "ProcessingModule" if mutate == "behavior_type" else "BehavioralTimeSeries"
    behavior = group_header(w, [("theta_at_base", theta), ("theta_filt", decoy)],
                            [vstr("namespace", "core"), vstr("neurodata_type", behavior_type)])
    acquisition = group_header(w, [("behavior", behavior)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("analysis", acquisition),
                                      ("general", acquisition)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                             (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), raw


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start: start + BLOCK])


def decode(payload: bytes, root: Path) -> tuple[dict[str, int], bytes, dict, dict]:
    store = H.BlockStore(root / "meta", len(payload), BLOCK)
    layout = W.read_layout(H.H5File(store, len(payload)))
    raw = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
    ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * layout["rows"]]
    return layout, raw, W.theta_stats(raw), W.timestamp_stats(ts, layout["rows"])


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="whisker_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta")
        try:
            decode(payload, root)
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
            return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def main() -> int:
    payload, expected_raw = make_file()
    with tempfile.TemporaryDirectory(prefix="whisker_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", skip={0})
        try:
            W.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload)))
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: missing superblock block was not reported")
        store_blocks(payload, root / "meta")
        layout, raw, stats, tstats = decode(payload, root)
        walked = V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload))
    if layout["rows"] != ROWS or layout["data_bytes"] != 8 * ROWS or walked != layout:
        raise SystemExit(f"selftest FAILED: layout {layout} / verify walk {walked}")
    if raw != expected_raw:
        raise SystemExit("selftest FAILED: located span differs from the synthetic float64 bytes")
    vstats = V.values_independent(raw)
    if stats != vstats or stats["nan_count"] != len(NAN_AT) or stats["max_nan_run"] != 2 \
            or stats["float32_exact_values"] != 1:
        raise SystemExit(f"selftest FAILED: stats {stats} vs {vstats}")
    ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * ROWS]
    vt = V.timestamps_independent(ts, ROWS)
    if tstats != vt or tstats["trials"] != 3 or tstats["irregular_steps"] != 0:
        raise SystemExit(f"selftest FAILED: timestamps {tstats} vs {vt}")
    print(f"selftest decode_ok rows={ROWS} nan={stats['nan_count']} range={stats['min']:.3f}..{stats['max']:.3f} "
          f"trials={tstats['trials']}")
    for case in ("chunked", "filtered", "f32_dtype", "rank2", "description", "unit", "conversion",
                 "behavior_type", "ts_length", "ts_nonincreasing", "ts_irregular", *BAD_BITS):
        bad, bad_raw = make_file(case)
        expect_failure(case, bad)
        if case in BAD_BITS:
            try:
                V.values_independent(bad_raw)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
        if case in ("ts_nonincreasing", "ts_irregular"):
            try:
                V.timestamps_independent(struct.pack(f"<{ROWS}d", *synthetic_times(case)), ROWS)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
    expect_failure("bad_eof", payload + b"\0" * 8)
    expect_failure("bad_signature", b"\0" + payload[1:])
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
