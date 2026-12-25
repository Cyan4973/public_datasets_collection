#!/usr/bin/env python3
"""Synthetic end-to-end self-test for both decode paths of the recipe.

Writes small DANDI:001211-like NWB/HDF5 files byte by byte (writer helpers
adapted from the accepted dandi_haesemeyer_zebrafish_plaid_fish_heading_f64
selftest): superblock v0, v1 object headers (with continuation blocks),
symbol-table groups, variable-length string attributes in a global heap, and
`/processing/behavior/BehavioralTimeSeries/accelerometer` with
  - `data`: (N, 1) H5T_IEEE_F64LE, deflate level 3, behind a two-level
    raw-data chunk B-tree, chunked either (C, 1) or padded (C, 2) whose second
    column is the zero fill beyond the dataspace (as in the real files);
    values are affine-lattice volts (offset + k * 0.000322039 V);
  - `starting_time`: contiguous scalar float64 with rate 30000.0 / seconds;
plus decoy `pupil` and `whisking` siblings. RUN_VALUES is lowered so the
leading run spans several chunks and is clipped inside one. The build path
(accel.py) and the verify path (verify_accel.py) must both reproduce the
column-0 values bit for bit, an absent block must raise MissingBlock,
corrupted variants must be rejected by both paths, and the flatline and
duplicate rules must give the same verdicts in both paths.
"""

from __future__ import annotations

import array
import hashlib
import math
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accel as A  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_accel as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
N = 12007
RUN = 5000
STEP = 0.00032203938
OFFSET = 1.9500372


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


def chunked(w: Writer, values: list[float], chunk: int, cols: int, dtype: bytes, element: int,
            attrs: list[bytes], mutate: str = "") -> int:
    """(rows, 1) deflate-3 dataset chunked (chunk, cols); cols == 2 pads column 1 with zeros."""
    rows = len(values)
    starts = list(range(0, rows, chunk))
    if mutate == "missing_chunk":
        starts = starts[:2] + starts[3:]
    code = "f" if element == 4 else "d"
    keys = []
    for start in starts:
        part = values[start : start + chunk] + [0.0] * max(0, start + chunk - rows)
        if cols == 2:
            flat = [x for v in part for x in (v, 0.0)]
            if mutate == "pad_nonzero" and start == chunk:
                flat[7] = 1.0
        else:
            flat = part
        block = struct.pack(f"<{len(flat)}{code}", *flat)
        stored = zlib.compress(block, 3)
        if mutate == "truncated_deflate" and start == chunk:
            stored = stored[:-6]
        address = w.add(stored)
        mask = 1 if mutate == "filter_mask" and start == 0 else 0
        keys.append((struct.pack("<IIQQQ", len(stored), mask, start, 0, 0), address))
    if mutate == "duplicate_chunk":
        keys.append(keys[0])
    end_key = struct.pack("<IIQQQ", 0, 0, rows, 0, 0)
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
    dataspace = struct.pack("<BBBB4xQQ", 1, 2, 0, 0, rows, 1)
    layout = struct.pack("<BBBQIII", 3, 2, 3, btree, chunk, cols, element)
    level = 4 if mutate == "deflate_level" else 3
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)
    shuffle = struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0)
    filters = [shuffle, deflate] if mutate == "shuffle" else [deflate]
    pipeline = struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, pipeline)] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=2)


def scalar_f64(w: Writer, value: float, attrs: list[bytes]) -> int:
    address = w.add(struct.pack("<d", value))
    msgs = [(H.MSG_DATASPACE, bytes([1, 0, 0, 0, 0, 0, 0, 0])), (H.MSG_DATATYPE, H.H5T_IEEE_F64LE),
            (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, address, 8))] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs)


def synthetic_values(mutate: str = "", seed: int = 1211) -> list[float]:
    rng = random.Random(seed)
    level, codes = 120, []
    while len(codes) < N:
        if rng.random() < 0.002:  # movement burst
            for i in range(rng.randint(50, 300)):
                codes.append(level + int(60 * math.sin(i / 7.0)) + rng.randint(-3, 3))
        else:
            codes.append(level + rng.choice((-2, -1, -1, 0, 0, 0, 1, 1, 2)))
    codes = codes[:N]
    if mutate == "constant":
        codes = [120] * N
        codes[10] = 121
    elif mutate == "rail":
        codes = [0 if i % 3 else 255 for i in range(N)]
        for i in range(0, 600, 30):
            codes[i] = 1 + i // 30
    values = [OFFSET + k * (0.0005 if mutate == "step" else STEP) for k in codes]
    if mutate == "off_lattice":
        values[RUN - 7] += STEP / 3
    elif mutate == "nan":
        values[40] = math.nan
    elif mutate == "inf":
        values[40] = math.inf
    elif mutate == "out_of_range":
        values[40] = 11.0
    elif mutate == "zeros":
        values[: int(0.6 * RUN)] = [0.0] * int(0.6 * RUN)
    return values


def make_file(cols: int, mutate: str = "", values: list[float] | None = None) -> tuple[bytes, list[float]]:
    values = synthetic_values(mutate) if values is None else values
    w = Writer()
    description = "body movement" if mutate == "description" else A.ACC_DESCRIPTION
    heap = GlobalHeap(w, ["TimeSeries", "BehavioralTimeSeries", "ProcessingModule", "core", description,
                          "pupil diameter of the subject measured over time", "no comments", "V", "mV",
                          "seconds", "a.u."])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    dtype, element = (F32LE, 4) if mutate == "f32_dtype" else (H.H5T_IEEE_F64LE, 8)
    chunk = 1500 if cols == 2 else 1000
    data = chunked(w, values, chunk, cols, dtype, element,
                   [vstr("unit", "mV" if mutate == "unit" else "V"),
                    f64_attr("conversion", 0.001 if mutate == "conversion" else 1.0),
                    f64_attr("offset", 0.0), f64_attr("resolution", -1.0)], mutate=mutate)
    start = scalar_f64(w, 1.0 / 30000.0, [f64_attr("rate", 1000.0 if mutate == "rate" else 30000.0),
                                          vstr("unit", "seconds")])
    series_attrs = [vstr("neurodata_type", "TimeSeries"), vstr("namespace", "core"),
                    vstr("description", description), vstr("comments", "no comments")]
    accel = group_header(w, [("data", data), ("starting_time", start)], series_attrs)
    decoys = []
    for name in ("pupil", "whisking"):
        d = chunked(w, [0.5 + 0.001 * (i % 97) for i in range(3000)], 1000, 1, H.H5T_IEEE_F64LE, 8,
                    [vstr("unit", "a.u.")])
        s = scalar_f64(w, 0.0, [f64_attr("rate", 30.0), vstr("unit", "seconds")])
        decoys.append((name, group_header(w, [("data", d), ("starting_time", s)],
                                          [vstr("neurodata_type", "TimeSeries"), vstr("namespace", "core"),
                                           vstr("description", "pupil diameter of the subject measured over time")])))
    bts = group_header(w, [("accelerometer", accel)] + decoys, [vstr("neurodata_type", "BehavioralTimeSeries")])
    behavior = group_header(w, [("BehavioralTimeSeries", bts)], [vstr("neurodata_type", "ProcessingModule")])
    processing = group_header(w, [("behavior", behavior)])
    root_btree, root_heap = group(w, [("processing", processing)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), values


def pins_of(payload: bytes) -> dict[str, object]:
    try:
        layout = A.read_layout(H.H5File(payload))
    except ValueError:
        return {}
    pins: dict[str, object] = {key: layout[key] for key in A.PIN_KEYS}
    pins["chunks"] = [{"chunk_index": i, "row_offset": c["row_offset"], "address": c["address"],
                       "stored_bytes": c["stored_bytes"], "sha256": ""} for i, c in enumerate(layout["lead_plan"])]
    return pins


def materialize(payload: bytes, root: Path, pins: dict[str, object], name: str = "test",
                skip: set[int] = frozenset()) -> dict[str, object]:
    """Lay the file out as download.sh would: meta/blk_*.bin plus the leading run file."""
    session: dict[str, object] = {
        "asset_id": "00000000-0000-0000-0000-" + hashlib.sha256(name.encode()).hexdigest()[:12], "size_bytes": len(payload),
        "session_label": f"sub-Thy1-1_ses-20240101T000000_obj-{name}", "subject": "Thy1_1",
        "sample_name": f"dandi001211_{name}", "session_start": "2024-01-01T09:00:00-05:00", "order": 1, **pins}
    meta = root / "sessions" / str(session["asset_id"]) / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), A.BLOCK_SIZE)):
        if number not in skip:
            (meta / f"blk_{number:06d}.bin").write_bytes(payload[start : start + A.BLOCK_SIZE])
    if "lead_start" in session:
        a, b = int(session["lead_start"]), int(session["lead_end"])
    else:  # the build path rejects this layout; give verify a run covering the file body
        a, b = 96, len(payload)
        session.update({"lead_start": a, "lead_end": b, "rows": N, "chunk_rows": 0, "chunk_cols": 0,
                        "lead_chunks": 0, "chunks": []})
    A.run_path(root, session, a).write_bytes(payload[a:b])
    return session


def verify_session(session: dict[str, object]) -> dict[str, str]:
    out = {k: str(v) for k, v in session.items() if k != "chunks"}
    return out


def verify_pins(session: dict[str, object]) -> list[dict[str, str]]:
    return [{k: str(v) for k, v in c.items()} for c in session["chunks"]]


def both_paths(root: Path, session: dict[str, object]):
    layout, data, values, _, _ = A.decode_session(root, session)
    stats, diffs = A.accel_stats(values)
    vdata, meta = V.independent_decode(root, verify_session(session), verify_pins(session))
    vstats, vdiffs, reasons = V.policy(vdata)
    if vdata != data:
        raise SystemExit("selftest FAILED: build and verify decode paths disagree")
    for key, value in vstats.items():
        if stats[key] != value:
            raise SystemExit(f"selftest FAILED: build/verify stat {key} {stats[key]} != {value}")
    if (diffs is None) != (vdiffs is None) or (diffs is not None and list(diffs) != vdiffs):
        raise SystemExit("selftest FAILED: lattice difference codes disagree")
    if (stats["quality"] == "ok") != (not reasons):
        raise SystemExit("selftest FAILED: flatline verdicts disagree")
    return layout, data, values, stats, diffs, (vdata, vstats, vdiffs, reasons)


def expect_failure(label: str, payload: bytes, pins: dict[str, object]) -> None:
    with tempfile.TemporaryDirectory(prefix="accel_selftest_") as tmp:
        root = Path(tmp)
        session = materialize(payload, root, pins)
        failures = []
        try:
            _, _, values, _, _ = A.decode_session(root, session)
            A.accel_stats(values)
        except (ValueError, H.MissingBlock) as exc:
            failures.append(f"build:{str(exc)[:60]}")
        try:
            vdata, _ = V.independent_decode(root, verify_session(session), verify_pins(session))
            V.policy(vdata)
        except (V.VerifyError, ValueError, H.MissingBlock) as exc:
            failures.append(f"verify:{str(exc)[:60]}")
    if len(failures) != 2:
        raise SystemExit(f"selftest FAILED: corrupted case {label!r} accepted by a decode path ({failures})")
    print(f"selftest reject_ok case={label} reasons={failures}")


def selection_cases(good_pins: dict[int, dict[str, object]]) -> None:
    """Flatline and duplicate verdicts must agree between the two paths."""
    base = synthetic_values()
    shifted = [v + 7 * STEP for v in base]
    near = list(base)
    rng = random.Random(7)
    for i in rng.sample(range(RUN), RUN // 10):
        near[i] = OFFSET + (round((base[i] - OFFSET) / STEP) + 1) * STEP  # next lattice level, exact
    other = synthetic_values(seed=99)
    cases = [("base", base, ""), ("other", other, ""), ("copy", base, "duplicate: identical bytes"),
             ("shifted", shifted, "duplicate: identical lattice-difference"), ("near", near, "duplicate: near-identical"),
             ("flat", synthetic_values("constant"), "flatline"), ("rail", synthetic_values("rail"), "flatline")]
    with tempfile.TemporaryDirectory(prefix="accel_selftest_") as tmp:
        root = Path(tmp)
        build_records: list[dict] = []
        kept: list[dict] = []
        for name, values, want in cases:
            payload, _ = make_file(2, values=values)
            session = materialize(payload, root, pins_of(payload), name=name)
            _, data, vals, stats, diffs, (vdata, vstats, vdiffs, reasons) = both_paths(root, session)
            build_records.append({"label": name, "subject": "Thy1_1", "sha256": hashlib.sha256(data).hexdigest(),
                                  "values": vals, "diffs": diffs, "stats": stats})
            A.select_one(build_records)
            rec = {"label": name, "subject": "Thy1_1", "digest": hashlib.sha256(vdata).hexdigest(), "stats": vstats,
                   "diffs": vdiffs, "reasons": reasons, "vals": array.array("d", vdata)}
            V.verdict(kept, rec)
            if not rec["drop"]:
                kept.append(rec)
            got_build, got_verify = build_records[-1]["drop"], rec["drop"]
            if got_build != got_verify or not got_build.startswith(want) or bool(want) != bool(got_build):
                raise SystemExit(f"selftest FAILED: selection case {name}: build={got_build!r} "
                                 f"verify={got_verify!r} want={want!r}")
            if not got_build:
                for key in ("max_same_subject_equal_value_share", "max_same_subject_equal_step_share"):
                    if stats[key] != vstats[key]:
                        raise SystemExit(f"selftest FAILED: {key} differs")
            print(f"selftest select_ok case={name} verdict={got_build or 'KEEP'}")


def main() -> int:
    A.RUN_VALUES = V.RUN_VALUES = RUN
    expected = struct.pack(f"<{RUN}d", *synthetic_values()[:RUN])
    good_pins = {}
    for cols in (1, 2):
        payload, _ = make_file(cols)
        pins = pins_of(payload)
        good_pins[cols] = pins
        with tempfile.TemporaryDirectory(prefix="accel_selftest_") as tmp:
            root = Path(tmp)
            session = materialize(payload, root, pins, skip={0})
            try:
                A.session_layout(root, session)
            except H.MissingBlock as missing:
                print(f"selftest missing_block_ok cols={cols} block={missing.index}")
            else:
                raise SystemExit("selftest FAILED: missing superblock block was not reported")
        with tempfile.TemporaryDirectory(prefix="accel_selftest_") as tmp:
            root = Path(tmp)
            session = materialize(payload, root, pins)
            layout, data, _, stats, _, _ = both_paths(root, session)
            if data != expected:
                raise SystemExit(f"selftest FAILED: cols={cols} decoded bytes differ from the synthetic source")
            want_lead = -(-RUN // (1500 if cols == 2 else 1000))
            if layout["lead_chunks"] != want_lead or layout["chunk_cols"] != cols:
                raise SystemExit(f"selftest FAILED: lead geometry {layout['lead_chunks']} != {want_lead}")
            if abs(stats["lattice_step_v"] / STEP - 1) > 1e-9 or stats["zero_count"] or stats["quality"] != "ok":
                raise SystemExit(f"selftest FAILED: stats {stats}")
            # A pinned chunk digest that does not match must be fatal in both paths.
            bad = dict(session)
            bad["chunks"] = [dict(c) for c in session["chunks"]]
            bad["chunks"][1]["sha256"] = "0" * 64
            failures = 0
            try:
                A.decode_session(root, bad)
            except ValueError:
                failures += 1
            try:
                V.independent_decode(root, verify_session(bad), verify_pins(bad))
            except V.VerifyError:
                failures += 1
            if failures != 2:
                raise SystemExit("selftest FAILED: chunk sha256 pin mismatch accepted")
        print(f"selftest decode_ok cols={cols} values={RUN} lead_chunks={layout['lead_chunks']} "
              f"distinct={stats['distinct_values']} step={stats['lattice_step_v']!r}")
    for cols, case in ((2, "pad_nonzero"), (1, "missing_chunk"), (2, "duplicate_chunk"), (1, "filter_mask"),
                       (2, "truncated_deflate"), (1, "shuffle"), (2, "deflate_level"), (1, "f32_dtype"),
                       (2, "unit"), (1, "conversion"), (2, "description"), (1, "rate"), (2, "step"),
                       (1, "off_lattice"), (2, "nan"), (1, "inf"), (2, "out_of_range"), (1, "zeros")):
        bad, _ = make_file(cols, case)
        # Layouts the build path rejects get the good file's pins, so the verify
        # path has to find the structural defect itself (not a pin mismatch).
        pins = pins_of(bad) or good_pins[cols]
        expect_failure(f"{case}/cols{cols}", bad, pins)
    payload, _ = make_file(2)
    expect_failure("bad_signature", b"\0" + payload[1:], {})
    expect_failure("pin_rows", payload, {**good_pins[2], "rows": N + 1})
    moved = {**good_pins[2], "chunks": [dict(c) for c in good_pins[2]["chunks"]]}
    moved["chunks"][2]["address"] += 8
    expect_failure("pin_chunk_address", payload, moved)
    selection_cases(good_pins)
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
