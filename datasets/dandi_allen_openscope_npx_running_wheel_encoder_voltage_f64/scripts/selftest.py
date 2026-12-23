#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny Allen-OpenScope-like NWB/HDF5 file byte by byte: superblock v0,
v1 object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), and /acquisition holding
raw_running_wheel_rotation (with the real `timestamps` dataset),
running_wheel_signal_voltage (contiguous unfiltered float64 `data`, unit 'V',
conversion 1.0, offset 0.0, resolution -1.0, and a `timestamps` SOFT link to
/acquisition/raw_running_wheel_rotation/timestamps, as in the real files) and
a decoy running_wheel_supply_voltage (constant 5 V). The signal is a
lattice-exact sawtooth v = (k + PHASE) * STEP with wraps and a stationary
stretch with one-code jitter. The file is exposed through a sparse 4 KiB
BlockStore exactly as download.sh caches it, for both pinned name pairs (the
001191 files use the `_new` suffix). wheel.read_layout and verify_wheel.walk
must locate the same spans, wheel.wheel_stats and
verify_wheel.values_independent must agree, the two timestamp classifiers must
agree, MissingBlock must be reported for an absent block, and every corrupted
variant (layout, filter, dtype, rank, description, unit, conversion, offset,
hard-linked or mis-targeted timestamps, timestamp length, non-increasing or
slow timestamps, +-Inf, NaN, negative value, -0.0, value above 5 V, off-lattice
values, a dyadic 5/8192 lattice, a constant trace, a mostly stationary trace)
must be rejected.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import verify_wheel as V  # noqa: E402
import wheel as W  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
ROWS = 3000
BLOCK = W.BLOCK_SIZE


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


def local_heap(w: Writer, strings: list[str]) -> tuple[int, dict[str, int]]:
    data = bytearray(8)
    offsets = {}
    for text in dict.fromkeys(strings):
        offsets[text] = len(data)
        data += pad8(text.encode() + b"\0")
    data_address = w.add(bytes(data))
    return w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address)), offsets


def group(w: Writer, entries: list[tuple[str, object]], two_level: bool = False) -> tuple[int, int]:
    """Symbol-table group; an entry value that is a str is a soft-link target path."""
    entries = sorted(entries)
    strings = [name for name, _ in entries] + [v for _, v in entries if isinstance(v, str)]
    heap, offsets = local_heap(w, strings)

    def leaf(chunk: list[tuple[str, object]]) -> int:
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, value in chunk:
            if isinstance(value, str):
                body += struct.pack("<QQII", offsets[name], UNDEF, 2, 0) + struct.pack("<I12x", offsets[value])
            else:
                body += struct.pack("<QQII16s", offsets[name], value, 0, 0, b"\0" * 16)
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


def group_header(w: Writer, entries: list[tuple[str, object]], attrs: list[bytes] = ()) -> int:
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


def synthetic_codes() -> list[int]:
    """Encoder codes: three ramps with wraps, a stationary stretch with jitter, a slow backward drift."""
    rng = random.Random(253)
    out = []
    k = 400
    for i in range(ROWS):
        if 1200 <= i < 1700:          # stationary with one-code jitter
            out.append(2000 + rng.choice((-1, 0, 0, 1)))
            continue
        if 2600 <= i:                 # slow backward drift
            k = max(8, k - rng.choice((0, 1, 2)))
        else:
            k += 3 + rng.randrange(9)
            if k > 3866:
                k -= 3858             # revolution wrap
        out.append(k)
    return out


def synthetic_values(mutate: str) -> list[float]:
    vals = [(k + W.PHASE) * W.STEP for k in synthetic_codes()]
    if mutate == "off_lattice":
        for i in range(100, 140):
            vals[i] += 0.4 * W.STEP
    elif mutate == "dyadic":
        vals = [round(v * 8192 / 5) * 5 / 8192 for v in vals]
    elif mutate == "constant":
        vals = [vals[0]] * ROWS
    elif mutate == "stationary":
        vals = [vals[0] if i % 6 else v for i, v in enumerate(vals)]  # 83% one value, > 256 distinct
    return vals


def synthetic_times(mutate: str) -> list[float]:
    rng = random.Random(60)
    out = [23.6]
    for k in range(1, ROWS):
        step = 0.01668 + rng.uniform(-0.0001, 0.0001)
        if k == 1500:
            step = 0.0501  # dropped frames: accepted, counted as long steps
        if mutate == "ts_slow":
            step *= 3.0
        out.append(out[-1] + step)
    if mutate == "ts_nonincreasing":
        out[900] = out[899]
    return out


BAD_BITS = {"pos_inf": 0x7FF0000000000000, "neg_inf": 0xFFF0000000000000,
            "nan": 0x7FF8000000000000,
            "negative": struct.unpack("<Q", struct.pack("<d", -0.0129))[0],
            "negative_zero": 0x8000000000000000,
            "over_5v": struct.unpack("<Q", struct.pack("<d", (3999 + W.PHASE) * W.STEP))[0]}


def signal_bytes(values: list[float], mutate: str) -> bytes:
    raw = bytearray(struct.pack(f"<{len(values)}d", *values))
    if mutate in BAD_BITS:
        raw[8 * 777: 8 * 777 + 8] = struct.pack("<Q", BAD_BITS[mutate])
    return bytes(raw)


def make_file(mutate: str = "", suffix: str = "") -> tuple[bytes, bytes]:
    series, rotation, supply = (f"running_wheel_signal_voltage{suffix}", f"raw_running_wheel_rotation{suffix}",
                                f"running_wheel_supply_voltage{suffix}")
    raw = signal_bytes(synthetic_values(mutate), mutate)
    times = synthetic_times(mutate)
    w = Writer()
    heap = GlobalHeap(w, ["TimeSeries", "no description", "wrong description", "V", "volts", "seconds",
                          "radians", "core", "NWBFile", "no comments"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    i64 = lambda name, value: attribute(name, bytes.fromhex("10080000080000000000400000000000"),  # noqa: E731
                                        struct.pack("<q", value))
    ts_rows = ROWS - 1 if mutate == "ts_length" else ROWS
    ts = dataset(w, struct.pack(f"<{ts_rows}d", *times[:ts_rows]), (ts_rows,), 8, H.H5T_IEEE_F64LE,
                 [vstr("unit", "seconds"), i64("interval", 1)])
    rot_data = dataset(w, struct.pack(f"<{ROWS}d", *[0.01 * i for i in range(ROWS)]), (ROWS,), 8,
                       H.H5T_IEEE_F64LE, [vstr("unit", "radians"), f64("conversion", 1.0)])
    rot = group_header(w, [("data", rot_data), ("timestamps", ts)],
                       [vstr("description", "no description"), vstr("neurodata_type", "TimeSeries")])
    data_attrs = [vstr("unit", "volts" if mutate == "unit" else "V"),
                  f64("conversion", 0.5 if mutate == "conversion" else 1.0),
                  f64("offset", 0.5 if mutate == "offset" else 0.0), f64("resolution", -1.0)]
    if mutate == "f32_dtype":
        f32 = struct.pack(f"<{ROWS}f", *struct.unpack(f"<{ROWS}d", raw))
        data = dataset(w, f32, (ROWS,), 4, F32LE, data_attrs, split=2)
    elif mutate == "rank2":
        data = dataset(w, raw, (ROWS // 2, 2), 8, H.H5T_IEEE_F64LE, data_attrs, split=2)
    else:
        data = dataset(w, raw, (ROWS,), 8, H.H5T_IEEE_F64LE, data_attrs, split=2,
                       chunked=mutate == "chunked", filtered=mutate == "filtered")
    if mutate == "hard_timestamps":
        ts_link: object = ts
    elif mutate == "soft_target":
        ts_link = f"/acquisition/{supply}/timestamps"
    else:
        ts_link = f"/acquisition/{rotation}/timestamps"
    description = "wrong description" if mutate == "description" else "no description"
    signal = group_header(w, [("data", data), ("timestamps", ts_link)],
                          [vstr("comments", "no comments"), vstr("description", description),
                           vstr("namespace", "core"), vstr("neurodata_type", "TimeSeries")])
    supply_data = dataset(w, struct.pack(f"<{ROWS}d", *([5.0] * ROWS)), (ROWS,), 8, H.H5T_IEEE_F64LE,
                          data_attrs)
    decoy = group_header(w, [("data", supply_data), ("timestamps", f"/acquisition/{rotation}/timestamps")],
                         [vstr("description", "no description"), vstr("neurodata_type", "TimeSeries")])
    acquisition = group_header(w, [(rotation, rot), (series, signal), (supply, decoy)])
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


def names(suffix: str) -> tuple[str, str]:
    return f"running_wheel_signal_voltage{suffix}", f"raw_running_wheel_rotation{suffix}"


def decode(payload: bytes, root: Path, suffix: str = "") -> tuple[dict[str, int], bytes, dict, dict]:
    store = H.BlockStore(root / "meta", len(payload), BLOCK)
    layout = W.read_layout(H.H5File(store, len(payload)), *names(suffix))
    raw = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
    ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * layout["rows"]]
    return layout, raw, W.wheel_stats(raw), W.timestamp_stats(ts, layout["rows"])


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="wheel_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta")
        try:
            decode(payload, root)
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
        else:
            raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted by wheel.py")
        if label in ("hard_timestamps", "soft_target", "description", "unit", "conversion", "offset",
                     "chunked", "filtered", "f32_dtype", "rank2", "ts_length"):
            try:
                V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload), *names(""))
            except (SystemExit, ValueError, KeyError):
                pass
            else:
                raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted by verify walk")


def main() -> int:
    for suffix in ("", "_new"):
        payload, expected_raw = make_file(suffix=suffix)
        with tempfile.TemporaryDirectory(prefix="wheel_selftest_") as tmp:
            root = Path(tmp)
            store_blocks(payload, root / "meta", skip={0})
            try:
                W.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload)),
                              *names(suffix))
            except H.MissingBlock as missing:
                print(f"selftest missing_block_ok block={missing.index}")
            else:
                raise SystemExit("selftest FAILED: missing superblock block was not reported")
            store_blocks(payload, root / "meta")
            layout, raw, stats, tstats = decode(payload, root, suffix)
            walked = V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload), *names(suffix))
        if layout["rows"] != ROWS or layout["data_bytes"] != 8 * ROWS or walked != layout:
            raise SystemExit(f"selftest FAILED: layout {layout} / verify walk {walked}")
        if raw != expected_raw:
            raise SystemExit("selftest FAILED: located span differs from the synthetic float64 bytes")
        codes = synthetic_codes()
        vstats = V.values_independent(raw)
        if stats != vstats or stats["code_min"] != min(codes) or stats["code_max"] != max(codes) \
                or stats["distinct_values"] != len(set(codes)) or stats["wraps"] < 3:
            raise SystemExit(f"selftest FAILED: stats {stats} vs {vstats}")
        ts = payload[layout["timestamps_address"]: layout["timestamps_address"] + 8 * ROWS]
        vt = V.timestamps_independent(ts, ROWS)
        if tstats != vt or tstats["long_steps"] != 1:
            raise SystemExit(f"selftest FAILED: timestamps {tstats} vs {vt}")
        print(f"selftest decode_ok suffix={suffix!r} rows={ROWS} codes={stats['code_min']}..{stats['code_max']} "
              f"distinct={stats['distinct_values']} wraps={stats['wraps']} f32={stats['float32_exact_values']} "
              f"step={tstats['median_step_s']:.5f}")
    value_cases = ("off_lattice", "dyadic", "constant", "stationary", *BAD_BITS)
    for case in ("chunked", "filtered", "f32_dtype", "rank2", "description", "unit", "conversion", "offset",
                 "hard_timestamps", "soft_target", "ts_length", "ts_nonincreasing", "ts_slow", *value_cases):
        bad, bad_raw = make_file(case)
        expect_failure(case, bad)
        if case in value_cases:
            try:
                V.values_independent(bad_raw)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
        if case in ("ts_nonincreasing", "ts_slow"):
            try:
                V.timestamps_independent(struct.pack(f"<{ROWS}d", *synthetic_times(case)), ROWS)
            except ValueError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: verify accepted {case}")
    payload, _ = make_file()
    expect_failure("bad_eof", payload + b"\0" * 8)
    expect_failure("bad_signature", b"\0" + payload[1:])
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
