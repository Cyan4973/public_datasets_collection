#!/usr/bin/env python3
"""Synthetic end-to-end self-test for both decode paths of the recipe.

Writes a small Haesemeyer-plaid-like NWB/HDF5 file byte by byte (writer
helpers adapted from the accepted dandi_ibl_bwm_spike_amplitudes_f64
selftest): superblock v0, v1 object headers (one with a continuation block),
symbol-table groups with names containing spaces, variable-length string
attributes in a global heap, and
`/processing/Recorded behavior data/Heading/Fish heading` with
  - `data`: (N, 1) H5T_IEEE_F64LE, chunked (C, 1), deflate level 4, behind a
    two-level raw-data chunk B-tree, with an edge chunk and a >64 KiB filler
    gap in the middle (so the chunks span two fetch runs), holding a leading
    NaN run, short NaN dropouts, held values and exact 0.0;
  - `timestamps`: (N,) float64 at 250 Hz, chunked (C,), deflate level 4;
plus a decoy `Position/Chamber position` sibling. The file is exposed through
a sparse 4 KiB BlockStore and run files exactly as download.sh caches them.
The build path (heading.py) and the verify path (verify_heading.py) must both
reproduce the values bit for bit, an absent block must raise MissingBlock,
and corrupted variants must be rejected.
"""

from __future__ import annotations

import math
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import heading as A  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_heading as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
N = 10007
CHUNK = 1000
LEAD = 300
NAN = struct.unpack("<d", bytes.fromhex("000000000000f87f"))[0]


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


def group(w: Writer, entries: list[tuple[str, int]]) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])
    body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(entries)))
    for name, address in entries:
        body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
    child = w.add(bytes(body))
    node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
    return w.add(node + struct.pack("<QQQ", 0, child, offsets[entries[-1][0]])), heap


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


def f64_attr(name: str, value: float) -> bytes:
    return attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))


def chunked(w: Writer, raw: bytes, rows: int, chunk: int, rank: int, dtype: bytes, element: int,
            attrs: list[bytes], mutate: str = "", gap_after: int | None = None) -> int:
    """Chunked deflate dataset of shape (rows,) or (rows, 1) behind a two-level chunk B-tree."""
    starts = list(range(0, rows, chunk))
    if mutate == "missing_chunk":
        starts = starts[:-1]
    keys = []
    for number, start in enumerate(starts):
        block = raw[start * element : (start + chunk) * element]
        block += b"\0" * (chunk * element - len(block))
        stored = zlib.compress(block, 4)
        if mutate == "truncated_deflate" and start == starts[-1]:
            stored = stored[:-6]
        address = w.add(stored)
        if gap_after is not None and number == gap_after:
            w.add(b"\xa5" * 70000)  # unrelated bytes: forces a second fetch run
        mask = 1 if mutate == "filter_mask" and start == 0 else 0
        keys.append((struct.pack("<II" + "Q" * (rank + 1), len(stored), mask, start, *([0] * rank)), address))
    if mutate == "duplicate_chunk":
        keys.append(keys[0])
    end_key = struct.pack("<II" + "Q" * (rank + 1), 0, 0, rows, *([0] * rank))
    half = len(keys) // 2
    leaves = []
    for part in (keys[:half], keys[half:]):
        node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(part), UNDEF, UNDEF)
        for key, address in part:
            node += key + struct.pack("<Q", address)
        leaves.append((part[0][0], w.add(node + end_key)))
    root = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", len(leaves), UNDEF, UNDEF)
    for key, address in leaves:
        root += key + struct.pack("<Q", address)
    btree = w.add(root + end_key)
    dims = (rows, 1) if rank == 2 else (rows,)
    cdims = (chunk, 1) if rank == 2 else (chunk,)
    dataspace = struct.pack("<BBBB4x" + "Q" * rank, 1, rank, 0, 0, *dims)
    layout = struct.pack("<BBBQ" + "I" * (rank + 1), 3, 2, rank + 1, btree, *cdims, element)
    level = 6 if mutate == "deflate_level" else 4
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)
    shuffle = struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0)
    filters = [shuffle, deflate] if mutate == "shuffle" else [deflate]
    pipeline = struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, pipeline)] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=2)


def synthetic_values(mutate: str = "") -> list[float]:
    rng = random.Random(485)
    values = [NAN] * LEAD
    current = math.atan2(1, 19)
    while len(values) < N:
        roll = rng.random()
        if roll < 0.02:
            values += [NAN] * rng.randint(1, 3)
            continue
        if roll < 0.35:
            dx, dy = rng.randint(-20, 20), rng.randint(-20, 20)
            if dx or dy:
                current = math.atan2(dy, dx) % math.tau
        values += [current] * rng.randint(1, 4)
    values = values[:N]
    values[LEAD + 5] = 0.0
    if mutate == "bad_nan":
        values[LEAD + 9] = struct.unpack("<d", bytes.fromhex("010000000000f87f"))[0]
    elif mutate == "inf":
        values[LEAD + 9] = math.inf
    elif mutate == "out_of_range":
        values[LEAD + 9] = math.tau
    elif mutate == "negative":
        values[LEAD + 9] = -0.25
    elif mutate == "constant":
        values = [NAN] * LEAD + [1.0] * (N - LEAD)
    elif mutate == "mostly_nan":
        values = values[:LEAD] + [NAN] * (N // 2) + values[LEAD + N // 2 :]
    return values


def synthetic_times(mutate: str = "") -> list[float]:
    times = [round(i * 0.004, 3) for i in range(N)]
    if mutate == "jitter":
        times = [t + (0.0015 if i % 3 == 1 else 0.0) for i, t in enumerate(times)]
    elif mutate == "backwards":
        times[500], times[501] = times[501], times[500]
    return times


def make_file(mutate: str = "") -> tuple[bytes, list[float], dict[str, int]]:
    values = synthetic_values(mutate)
    times = synthetic_times(mutate)
    w = Writer()
    description = "Absolute fish heading in Radians." if mutate == "description" else A.HEADING_DESCRIPTION
    heap = GlobalHeap(w, ["SpatialSeries", "CompassDirection", "Position", "ProcessingModule", "core",
                          description, "Chamber position", "Down", "radians", "degrees", "seconds", "mm"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    dtype, element = (F32LE, 4) if mutate == "f32_dtype" else (H.H5T_IEEE_F64LE, 8)
    raw = struct.pack(f"<{N}{'f' if element == 4 else 'd'}", *values)
    unit = "degrees" if mutate == "unit" else "radians"
    conversion = 0.5 if mutate == "conversion" else 1.0
    data = chunked(w, raw, N, CHUNK, 2, dtype, element,
                   [vstr("unit", unit), f64_attr("conversion", conversion), f64_attr("resolution", -1.0)],
                   mutate=mutate, gap_after=4)
    ts_chunk = 900 if mutate == "ts_chunk" else CHUNK
    stamps = chunked(w, struct.pack(f"<{N}d", *times), N, ts_chunk, 1, H.H5T_IEEE_F64LE, 8,
                     [vstr("unit", "seconds")])
    reference = object_header(w, [(H.MSG_DATASPACE, bytes([1, 0, 0, 0, 0, 0, 0, 0])), (H.MSG_DATATYPE, VLEN_STR),
                                  (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(heap.ref("Down")), 16))])
    fish = group_header(w, [("data", data), ("reference_frame", reference), ("timestamps", stamps)],
                        [vstr("neurodata_type", "SpatialSeries"), vstr("namespace", "core"),
                         vstr("description", description)])
    decoy_data = chunked(w, struct.pack(f"<{2 * N}d", *[0.125 * (i % 977) for i in range(2 * N)]), 2 * N,
                         CHUNK, 1, H.H5T_IEEE_F64LE, 8, [vstr("unit", "mm")])
    decoy = group_header(w, [("data", decoy_data)], [vstr("neurodata_type", "SpatialSeries")])
    heading = group_header(w, [("Fish heading", fish)], [vstr("neurodata_type", "CompassDirection")])
    position = group_header(w, [("Chamber position", decoy)], [vstr("neurodata_type", "Position")])
    behavior = group_header(w, [("Heading", heading), ("Position", position)],
                            [vstr("neurodata_type", "ProcessingModule")])
    processing = group_header(w, [("Recorded behavior data", behavior)])
    root_btree, root_heap = group(w, [("processing", processing)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    payload = bytes(w.buf)
    f = H.H5File(payload)
    pins = {}
    try:
        layout = A.read_layout(f)
        pins = {key: layout[key] for key in A.PIN_KEYS}
    except ValueError:
        pass  # corrupted variants: pins stay empty, the session fixture fills the good file's pins
    return payload, values, pins


GOOD_PINS: dict[str, int] = {}


def materialize(payload: bytes, root: Path, pins: dict[str, int], skip: set[int] = frozenset()) -> dict[str, object]:
    """Lay the file out as download.sh would: meta/blk_*.bin plus the planned run files."""
    session = {"asset_id": "00000000-0000-0000-0000-000000000485", "size_bytes": len(payload),
               "session_label": "sub-test_ses-20230101T000000", "sample_name": "dandi000485_test",
               "dandiset": "000485", "subject": "test", "session_start": "2023-01-01T00:00:00-05:00",
               "order": 1, **GOOD_PINS, **pins}
    meta = root / "sessions" / session["asset_id"] / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), A.BLOCK_SIZE)):
        if number not in skip:
            (meta / f"blk_{number:06d}.bin").write_bytes(payload[start : start + A.BLOCK_SIZE])
    try:
        layout = A.read_layout(H.H5File(payload))
    except ValueError:
        # The build path rejects this layout; give the verify path one run per
        # kind covering the whole file body so its own structural checks run.
        for kind in ("data", "timestamps"):
            A.run_path(root, session, kind, 96).write_bytes(payload[96:])
        return session
    for kind, key in (("data", "data_plan"), ("timestamps", "timestamps_plan")):
        for start, end in A.coalesce(layout[key]):
            A.run_path(root, session, kind, start).write_bytes(payload[start:end])
    return session


def both_paths(root: Path, session: dict[str, object]) -> tuple[bytes, bytes]:
    layout, data, ts, runs = A.decode_session(root, session)
    A.heading_stats(data)
    A.timestamp_stats(ts, int(layout["rows"]))
    vdata, vts, _ = V.independent_decode(root, {k: str(v) for k, v in session.items()})
    V.policy(vdata)
    V.clock(vts)
    if (vdata, vts) != (data, ts):
        raise ValueError("build and verify decode paths disagree")
    return data, ts


def expect_failure(label: str, payload: bytes, pins: dict[str, int]) -> None:
    with tempfile.TemporaryDirectory(prefix="heading_selftest_") as tmp:
        root = Path(tmp)
        session = materialize(payload, root, pins)
        failures = []
        try:
            layout, data, ts, _ = A.decode_session(root, session)
            A.heading_stats(data)
            A.timestamp_stats(ts, int(layout["rows"]))
        except (ValueError, H.MissingBlock) as exc:
            failures.append(f"build:{str(exc)[:60]}")
        try:
            vdata, vts, _ = V.independent_decode(root, {k: str(v) for k, v in session.items()})
            V.policy(vdata)
            V.clock(vts)
        except (V.VerifyError, ValueError, H.MissingBlock) as exc:
            failures.append(f"verify:{str(exc)[:60]}")
    if len(failures) != 2:
        raise SystemExit(f"selftest FAILED: corrupted case {label!r} accepted by a decode path ({failures})")
    print(f"selftest reject_ok case={label} reasons={failures}")


def main() -> int:
    A.MIN_DISTINCT_FINITE = V.DISTINCT_LIMIT = 100
    payload, values, pins = make_file()
    GOOD_PINS.update(pins)
    expected = struct.pack(f"<{N}d", *values)
    with tempfile.TemporaryDirectory(prefix="heading_selftest_") as tmp:
        root = Path(tmp)
        session = materialize(payload, root, {}, skip={0})
        try:
            A.session_layout(root, session)
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: missing superblock block was not reported")
    with tempfile.TemporaryDirectory(prefix="heading_selftest_") as tmp:
        root = Path(tmp)
        session = materialize(payload, root, {})
        layout = A.session_layout(root, session)
        runs = A.coalesce(layout["data_plan"])
        if len(runs) != 2 or layout["data_plan"][-1]["valid_elements"] != N % CHUNK:
            raise SystemExit(f"selftest FAILED: run/edge geometry runs={len(runs)}")
        data, ts = both_paths(root, session)
        if data != expected or ts != struct.pack(f"<{N}d", *synthetic_times()):
            raise SystemExit("selftest FAILED: decoded bytes differ from the synthetic source")
        stats = A.heading_stats(data)
        if stats["leading_nan_run"] != LEAD or stats["zero_count"] < 1 or stats["nan_count"] <= LEAD:
            raise SystemExit(f"selftest FAILED: stats {stats}")
        vstats = V.policy(data)
        for key, value in stats.items():
            if vstats[key] != value:
                raise SystemExit(f"selftest FAILED: build/verify stat {key} {value} != {vstats[key]}")
    print(f"selftest decode_ok values={N} chunks={len(layout['data_plan'])} data_runs={len(runs)} "
          f"nan={stats['nan_count']} lead={stats['leading_nan_run']} distinct={stats['distinct_finite_values']}")
    for case in ("missing_chunk", "duplicate_chunk", "filter_mask", "truncated_deflate", "shuffle", "deflate_level",
                 "f32_dtype", "unit", "conversion", "description", "ts_chunk", "bad_nan", "inf", "out_of_range",
                 "negative", "constant", "mostly_nan", "jitter", "backwards"):
        bad, _, bad_pins = make_file(case)
        expect_failure(case, bad, bad_pins)
    expect_failure("bad_signature", b"\0" + payload[1:], {})
    expect_failure("pin_rows", payload, {"rows": N + 1})
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
