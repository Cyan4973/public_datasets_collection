#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny DANDI:000678-like NWB/HDF5 file byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), /acquisition holding a decoy
post_hoc_pupil_diameter TimeSeries and pupil_diameter with its description, a
contiguous unfiltered float64 `data` dataset (unit 'pixels', conversion 1.0,
6-decimal values, a few exact-zero failed fits and two quiet NaN) and a
contiguous float64 `timestamps` dataset (~29.5 Hz frames with jitter and one
long step). The file is exposed through a sparse 4 KiB BlockStore exactly as
download.sh caches it. pupil.read_layout and verify_pupil.walk must locate the
same spans, pupil.pupil_stats and verify_pupil.values_independent must agree,
the two timestamp classifiers must agree, MissingBlock must be reported for an
absent block, and every corrupted variant (layout, filter, dtype, rank,
description, unit, conversion, timestamp length, +-Inf, NaN payload, negative
value, out-of-range value, off-lattice values, non-increasing or slow
timestamps) must be rejected.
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
import pupil as P  # noqa: E402
import verify_pupil as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
ROWS = 3000
BLOCK = P.BLOCK_SIZE
ZERO_AT = (40, 41, 42, 1999)
NAN_AT = (700, 701)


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


def synthetic_pupil(mutate: str) -> list[float]:
    """A pupil-length-like trace: slow arousal drift + noise, written with 6 decimals."""
    rng = random.Random(678)
    out = [round(30.0 + 6.0 * math.sin(i / 400.0) + rng.gauss(0.0, 0.8), 6) for i in range(ROWS)]
    out[10] = 30.5  # float32-exact value: counted, not rejected
    for i in ZERO_AT:
        out[i] = 0.0
    if mutate == "off_lattice":
        for i in range(100, 200):
            out[i] = 30.0 + math.pi * i / 1000.0
    return out


def synthetic_times(mutate: str) -> list[float]:
    rng = random.Random(29)
    out = [32.02]
    for k in range(1, ROWS):
        step = 0.0339 + rng.uniform(-0.0015, 0.001)
        if k == 1500:
            step = 0.25
        if mutate == "ts_slow":
            step *= 3.0
        if mutate == "ts_dropped" and k % 8 == 0:
            step *= 2.0
        if mutate == "ts_gap" and k == 2500:
            step = 75.0
        if mutate == "ts_pause" and k == 2500:
            step = 30.0  # one acquisition pause (realized max 26.8 s): accepted
        out.append(out[-1] + step)
    if mutate == "ts_nonincreasing":
        out[900] = out[899]
    return out


BAD_BITS = {"pos_inf": 0x7FF0000000000000, "neg_inf": 0xFFF0000000000000,
            "nan_payload": 0x7FF8000000000001,
            "negative": struct.unpack("<Q", struct.pack("<d", -3.25))[0],
            "negative_zero": 0x8000000000000000,
            "out_of_range": struct.unpack("<Q", struct.pack("<d", 2000.0))[0]}


def pupil_bytes(values: list[float], mutate: str) -> bytes:
    raw = bytearray(struct.pack(f"<{len(values)}d", *values))
    raw[8 * NAN_AT[0]: 8 * NAN_AT[0] + 8] = struct.pack("<Q", 0x7FF8000000000000)
    raw[8 * NAN_AT[1]: 8 * NAN_AT[1] + 8] = struct.pack("<Q", 0xFFF8000000000000)
    if mutate in BAD_BITS:
        raw[8 * 777: 8 * 777 + 8] = struct.pack("<Q", BAD_BITS[mutate])
    return bytes(raw)


def make_file(mutate: str = "") -> tuple[bytes, bytes]:
    raw = pupil_bytes(synthetic_pupil(mutate), mutate)
    times = synthetic_times(mutate)
    w = Writer()
    decoy_text = "Pixel length of the long axis of the pupil per frame calculated post hoc."
    heap = GlobalHeap(w, ["TimeSeries", P.PUPIL_DESCRIPTION, "wrong description", decoy_text, "pixels",
                          "pixel", "seconds", "core", "NWBFile", "no comments"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    i64 = lambda name, value: attribute(name, bytes.fromhex("1008000008000000000040000000000000"[:32]),  # noqa: E731
                                        struct.pack("<q", value))
    data_attrs = [vstr("unit", "pixel" if mutate == "unit" else "pixels"),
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
    description = "wrong description" if mutate == "description" else P.PUPIL_DESCRIPTION
    pupil = group_header(w, [("data", data), ("timestamps", ts)],
                         [vstr("comments", "no comments"), vstr("description", description),
                          vstr("namespace", "core"), vstr("neurodata_type", "TimeSeries")])
    decoy_data = dataset(w, struct.pack(f"<{ROWS}d", *([1.0] * ROWS)), (ROWS,), 8, H.H5T_IEEE_F64LE,
                         [vstr("unit", "pixels")])
    decoy = group_header(w, [("data", decoy_data), ("timestamps", ts)],
                         [vstr("description", decoy_text), vstr("neurodata_type", "TimeSeries")])
    acquisition = group_header(w, [("post_hoc_pupil_diameter", decoy), ("pupil_diameter", pupil)])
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
    layout = P.read_layout(H.H5File(store, len(payload)))
    raw = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
    ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * layout["rows"]]
    return layout, raw, P.pupil_stats(raw), P.timestamp_stats(ts, layout["rows"])


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="pupil_selftest_") as tmp:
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
    with tempfile.TemporaryDirectory(prefix="pupil_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", skip={0})
        try:
            P.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload)))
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
            or stats["zero_count"] != len(ZERO_AT) or stats["float32_exact_values"] != 1 + len(ZERO_AT) \
            or stats["six_decimal_values"] != ROWS - len(NAN_AT):
        raise SystemExit(f"selftest FAILED: stats {stats} vs {vstats}")
    ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * ROWS]
    vt = V.timestamps_independent(ts, ROWS)
    if tstats != vt or tstats["long_steps"] != 1 or tstats["steps_in_band"] != ROWS - 2:
        raise SystemExit(f"selftest FAILED: timestamps {tstats} vs {vt}")
    print(f"selftest decode_ok rows={ROWS} nan={stats['nan_count']} zeros={stats['zero_count']} "
          f"range={stats['min']:.3f}..{stats['max']:.3f} step={tstats['median_step_s']:.5f}")
    for case in ("chunked", "filtered", "f32_dtype", "rank2", "description", "unit", "conversion",
                 "ts_length", "ts_nonincreasing", "ts_slow", "ts_dropped", "ts_gap", "off_lattice", *BAD_BITS):
        bad, bad_raw = make_file(case)
        expect_failure(case, bad)
        if case in BAD_BITS or case == "off_lattice":
            try:
                V.values_independent(bad_raw)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
        if case in ("ts_nonincreasing", "ts_slow", "ts_dropped", "ts_gap"):
            try:
                V.timestamps_independent(struct.pack(f"<{ROWS}d", *synthetic_times(case)), ROWS)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
    paused = struct.pack(f"<{ROWS}d", *synthetic_times("ts_pause"))
    if P.timestamp_stats(paused, ROWS) != V.timestamps_independent(paused, ROWS):
        raise SystemExit("selftest FAILED: ts_pause stats differ")
    print("selftest accept_ok case=ts_pause (one 30 s step)")
    dead = bytes(8 * ROWS)
    nearly = bytearray(dead)
    nearly[8 * 5: 8 * 6] = struct.pack("<d", 12.468287)
    if P.excluded_check(dead) != ROWS or P.excluded_check(bytes(nearly)) != ROWS - 1:
        raise SystemExit("selftest FAILED: failed-fit exclusion check")
    try:
        P.excluded_check(expected_raw)
    except ValueError as exc:
        print(f"selftest reject_ok case=excluded_not_dead reason={str(exc)!r}")
    else:
        raise SystemExit("selftest FAILED: a live trace passed the failed-fit exclusion check")
    try:
        P.pupil_stats(dead)
    except ValueError:
        print("selftest reject_ok case=all_zero_trace (fatal unless pinned as excluded)")
    else:
        raise SystemExit("selftest FAILED: all-zero trace accepted")
    expect_failure("bad_eof", payload + b"\0" * 8)
    expect_failure("bad_signature", b"\0" + payload[1:])
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
