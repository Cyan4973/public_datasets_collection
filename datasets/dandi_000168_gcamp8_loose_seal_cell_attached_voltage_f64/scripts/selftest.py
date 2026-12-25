#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path and value policy.

Writes a tiny DANDI:000168-like NWB/HDF5 file byte by byte (builder adapted
from the accepted dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64
selftest): superblock v0, v1 object headers (one with a continuation block),
symbol-table groups (root behind a two-level group B-tree) and /acquisition
holding 'Registered movie 0' (TwoPhotonSeries decoy), 'loose seal recording for
movie 0' (VoltageClampSeries, earlier movie), 'loose seal recording for movie 1'
(the CurrentClampSeries target: contiguous unfiltered float64 data with unit
'volts', conversion 1.0, resolution NaN; scalar gain 0.02; scalar starting_time
with rate 50000.0; an electrode soft link) and 'loose seal stimulus for movie 1'
(CurrentClampStimulusSeries decoy). Values sit on an affine lattice
v = V0 + k * STEP (spiky random walk). The file is exposed through a sparse
BlockStore exactly as download.sh caches it. lsr.read_layout and
verify_lsr.walk must locate the same span, lsr.lsr_stats and
verify_lsr.values_independent must agree, MissingBlock must be reported for an
absent block, and every corrupted variant must be rejected.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lsr as L  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_lsr as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
ROWS = 3000
BLOCK = L.BLOCK_SIZE
STEP = 3.28896036e-5
V0 = 0.0012345678
SERIES = "loose seal recording for movie 1"
assert BLOCK == V.BLOCK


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
    """Baseline noise of a few codes with slow drift and sparse spike waveforms."""
    rng = random.Random(168)
    out = []
    base = 40
    for i in range(ROWS):
        if i % 500 == 0:
            base += rng.choice((-1, 0, 1))
        k = base + rng.choice((-2, -1, -1, 0, 0, 0, 1, 1, 2))
        phase = i % 400
        if phase < 12:  # extracellular spike: sharp negative then positive lobe
            k += (-60, -120, -90, -30, 20, 45, 50, 40, 25, 12, 5, 2)[phase]
        out.append(k)
    return out


def synthetic_values(mutate: str) -> list[float]:
    codes = synthetic_codes()
    step = 2 * STEP if mutate == "other_step" else STEP
    vals = [V0 + k * step for k in codes]
    if mutate == "off_lattice":
        for i in range(100, 140):
            vals[i] += 0.4 * STEP
    elif mutate == "dyadic":
        vals = [round(v * 2**15) / 2**15 for v in vals]
    elif mutate == "constant":
        vals = [vals[0]] * ROWS
    elif mutate == "dominated":
        vals = [vals[0] if i % 5 else v for i, v in enumerate(vals)]
    return vals


BAD_BITS = {"pos_inf": 0x7FF0000000000000, "neg_inf": 0xFFF0000000000000, "nan": 0x7FF8000000000000,
            "huge": struct.unpack("<Q", struct.pack("<d", V0 + 40000 * STEP))[0]}


def signal_bytes(values: list[float], mutate: str) -> bytes:
    raw = bytearray(struct.pack(f"<{len(values)}d", *values))
    if mutate in BAD_BITS:
        raw[8 * 777: 8 * 777 + 8] = struct.pack("<Q", BAD_BITS[mutate])
    return bytes(raw)


def make_file(mutate: str = "") -> tuple[bytes, bytes]:
    raw = signal_bytes(synthetic_values(mutate), mutate)
    w = Writer()
    heap = GlobalHeap(w, ["CurrentClampSeries", "VoltageClampSeries", "CurrentClampStimulusSeries",
                          "TwoPhotonSeries", "core", "volts", "amperes", "seconds", "no description", "NWBFile"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    scalar = lambda value, attrs=(): dataset(w, struct.pack("<d", value), (), 8, H.H5T_IEEE_F64LE,  # noqa: E731
                                             list(attrs))
    data_attrs = [vstr("unit", "amperes" if mutate == "unit" else "volts"),
                  f64("conversion", 0.5 if mutate == "conversion" else 1.0), f64("resolution", float("nan"))]
    if mutate == "f32_dtype":
        f32 = struct.pack(f"<{ROWS}f", *struct.unpack(f"<{ROWS}d", raw))
        data = dataset(w, f32, (ROWS,), 4, F32LE, data_attrs, split=2)
    elif mutate == "rank2":
        data = dataset(w, raw, (ROWS // 2, 2), 8, H.H5T_IEEE_F64LE, data_attrs, split=2)
    else:
        data = dataset(w, raw, (ROWS,), 8, H.H5T_IEEE_F64LE, data_attrs, split=2,
                       chunked=mutate == "chunked", filtered=mutate == "filtered")
    start = scalar(0.0, [f64("rate", 10000.0 if mutate == "rate" else 50000.0), vstr("unit", "seconds")])
    gain = scalar(0.01 if mutate == "gain" else 0.02)
    members = [("data", data), ("starting_time", start), ("gain", gain), ("bias_current", scalar(0.0)),
               ("electrode", "/general/intracellular_ephys/Micropipette")]
    target_type = "VoltageClampSeries" if mutate == "vc_type" else "CurrentClampSeries"
    target = group_header(w, members, [vstr("namespace", "core"), vstr("neurodata_type", target_type),
                                       vstr("description", "no description")])
    other = dataset(w, struct.pack(f"<{ROWS}d", *([1e-10] * ROWS)), (ROWS,), 8, H.H5T_IEEE_F64LE,
                    [vstr("unit", "amperes"), f64("conversion", 1.0)])
    earlier_type = "CurrentClampSeries" if mutate == "earlier_cc" else "VoltageClampSeries"
    earlier = group_header(w, [("data", other), ("starting_time", start), ("gain", gain)],
                           [vstr("namespace", "core"), vstr("neurodata_type", earlier_type)])
    stim = group_header(w, [("data", other)], [vstr("namespace", "core"),
                                               vstr("neurodata_type", "CurrentClampStimulusSeries")])
    movie = group_header(w, [("data", other)], [vstr("neurodata_type", "TwoPhotonSeries")])
    acquisition = group_header(w, [("Registered movie 0", movie), ("loose seal recording for movie 0", earlier),
                                   (SERIES, target), ("loose seal stimulus for movie 1", stim)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("analysis", movie),
                                      ("general", movie)], two_level=True)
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


def decode(payload: bytes, root: Path) -> tuple[dict, bytes]:
    store = H.BlockStore(root / "meta", len(payload), BLOCK)
    layout = L.read_layout(H.H5File(store, len(payload)), SERIES, 1)
    raw = payload[layout["data_address"]: layout["data_address"] + 8 * layout["rows"]]
    L.lsr_stats(raw)
    return layout, raw


LAYOUT_CASES = ("chunked", "filtered", "f32_dtype", "rank2", "unit", "conversion", "gain", "rate", "vc_type",
                "earlier_cc")
VALUE_CASES = ("off_lattice", "other_step", "dyadic", "constant", "dominated", *BAD_BITS)


def expect_failure(label: str, payload: bytes) -> None:
    with tempfile.TemporaryDirectory(prefix="lsr_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta")
        try:
            decode(payload, root)
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
        else:
            raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted by lsr.py")
        if label in LAYOUT_CASES:
            try:
                V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload), SERIES, 1)
            except (SystemExit, ValueError, KeyError):
                pass
            else:
                raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted by verify walk")


def main() -> int:
    payload, expected_raw = make_file()
    with tempfile.TemporaryDirectory(prefix="lsr_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "meta", skip={0})
        try:
            L.read_layout(H.H5File(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload)), SERIES, 1)
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: missing superblock block was not reported")
        store_blocks(payload, root / "meta")
        layout, raw = decode(payload, root)
        walked = V.walk(H.BlockStore(root / "meta", len(payload), BLOCK), len(payload), SERIES, 1)
    if layout["rows"] != ROWS or walked != {"rows": ROWS, "data_address": layout["data_address"]}:
        raise SystemExit(f"selftest FAILED: layout {layout} / verify walk {walked}")
    if raw != expected_raw:
        raise SystemExit("selftest FAILED: located span differs from the synthetic float64 bytes")
    stats = L.lsr_stats(raw)
    vstats = V.values_independent(raw)
    codes = synthetic_codes()
    for key, value in vstats.items():
        if stats[key] != value:
            raise SystemExit(f"selftest FAILED: {key} lsr={stats[key]!r} verify={value!r}")
    if stats["distinct_values"] != len(set(codes)) or stats["lattice_span_steps"] != max(codes) - min(codes) \
            or abs(stats["lattice_step_v"] / STEP - 1) > 1e-9 or stats["float32_exact_values"]:
        raise SystemExit(f"selftest FAILED: stats {stats}")
    print(f"selftest decode_ok rows={ROWS} distinct={stats['distinct_values']} "
          f"span={stats['lattice_span_steps']} step={stats['lattice_step_v']:.9e} "
          f"dev={stats['lattice_max_dev_steps']:.1e} top={stats['top_count']}")
    for case in (*LAYOUT_CASES, *VALUE_CASES):
        bad, bad_raw = make_file(case)
        expect_failure(case, bad)
        if case in VALUE_CASES:
            try:
                V.values_independent(bad_raw)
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
