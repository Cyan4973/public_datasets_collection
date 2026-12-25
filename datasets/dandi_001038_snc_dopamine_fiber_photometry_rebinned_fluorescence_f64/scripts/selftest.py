#!/usr/bin/env python3
"""Synthetic end-to-end self-test for both decode paths of the recipe.

Writes small DANDI:001038-like NWB/HDF5 files byte by byte. The writer helpers are adapted from
the accepted dandi_001211_mouse_body_accelerometer_voltage_lattice_f64 selftest. Each file has
superblock v0, v1 object headers (with continuation blocks), symbol-table groups,
variable-length string attributes in a global heap, and
``/acquisition/FiberPhotometryResponseSeries`` holding:
  - ``data``: (N,) or (N, 2) H5T_IEEE_F64LE stored as ONE deflate(4) chunk, as in the real
    files. Values are means of 40 samples of a 0.0025941 V scope lattice, with an interior
    NaN bin and a trailing NaN run (0xFFF8000000000000), as in the real files;
  - ``starting_time``: a contiguous scalar float64, rate 100.0, unit seconds;
  - ``fiber_photometry_table_region``: a placeholder member.
A decoy ``FiberPhotometryResponseSeriesIsosbestic`` sibling holds different values.

The checks:
  - the build path (fp.py) and the verify path (verify_fp.py) must both reproduce each fiber
    column bit for bit;
  - an absent metadata block must raise MissingBlock;
  - 17 corrupted variants must be rejected by both paths;
  - an end-to-end build+verify over synthetic sessions must agree on kept and dropped traces
    (duplicate, constant fiber, NaN-heavy).
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fp as A  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_fp as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
N = 6007
STEP = 0.0025941
TAIL = 30
NAN = struct.unpack("<d", struct.pack("<Q", 0xFFF8000000000000))[0]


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


def photometry_data(w: Writer, traces: list[list[float]], attrs: list[bytes], mutate: str = "") -> int:
    """(N,) or (N, cols) float64 dataset stored as one deflate-4 chunk (unless mutated)."""
    rows, cols = len(traces[0]), len(traces)
    one_d = cols == 1 and mutate != "three_cols"
    if mutate == "three_cols":
        traces = traces + [traces[0]] * (3 - cols) if cols < 3 else traces
        cols = 3
    flat = [traces[c][r] for r in range(rows) for c in range(cols)]
    dtype, element, code = (F32LE, 4, "f") if mutate == "f32_dtype" else (H.H5T_IEEE_F64LE, 8, "d")
    chunk_rows = rows // 2 + 1 if mutate == "two_chunks" else rows
    keys = []
    for start in range(0, rows, chunk_rows):
        part = flat[start * cols : (start + chunk_rows) * cols]
        part += [0.0] * (chunk_rows * cols - len(part))
        block = struct.pack(f"<{len(part)}{code}", *part)
        if mutate == "shuffle":
            block = bytes(block[i::element][j] for j in range(len(block) // element) for i in range(element))
        stored = zlib.compress(block, 4)
        if mutate == "truncated_deflate":
            stored = stored[:-6]
        address = w.add(stored)
        mask = 1 if mutate == "filter_mask" else 0
        offs = (start, 0) if one_d else (start, 0, 0)
        keys.append((struct.pack(f"<II{len(offs)}Q", len(stored), mask, *offs), address))
    end_offs = (rows, 0) if one_d else (rows, 0, 0)
    node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), UNDEF, UNDEF)
    for key, address in keys:
        node += key + struct.pack("<Q", address)
    btree = w.add(node + struct.pack(f"<II{len(end_offs)}Q", 0, 0, *end_offs))
    if one_d:
        dataspace = struct.pack("<BBBB4xQ", 1, 1, 0, 0, rows)
        layout = struct.pack("<BBBQII", 3, 2, 2, btree, chunk_rows, element)
    else:
        dataspace = struct.pack("<BBBB4xQQ", 1, 2, 0, 0, rows, cols)
        layout = struct.pack("<BBBQIII", 3, 2, 3, btree, chunk_rows, cols, element)
    level = 3 if mutate == "deflate_level" else 4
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


def synthetic_traces(fibers: int, seed: int = 1038, mutate: str = "") -> list[list[float]]:
    rng = random.Random(seed)
    traces = []
    for fiber in range(fibers):
        offset = 0.3 + 0.2 * fiber
        level = 4000 + 300 * fiber
        out = []
        for _ in range(N):
            level += rng.choice((-3, -1, 0, 0, 1, 3)) + (1 if level < 3900 else -1 if level > 4300 else 0)
            out.append(offset + (level + rng.randint(-400, 400)) * STEP / 40.0)
        out[1999] = NAN
        out[N - TAIL:] = [NAN] * TAIL
        traces.append(out)
    if mutate == "inf":
        traces[0][40] = math.inf
    elif mutate == "snan":
        traces[0][41] = struct.unpack("<d", struct.pack("<Q", 0x7FF4000000000001))[0]
    elif mutate == "out_of_range":
        traces[-1][42] = 12.5
    return traces


def make_file(fibers: int, mutate: str = "", traces: list[list[float]] | None = None) -> bytes:
    traces = synthetic_traces(fibers, mutate=mutate) if traces is None else traces
    w = Writer()
    description = "Raw green fluorescence" if mutate == "description" else A.SERIES_DESCRIPTION
    iso = "Raw green fluorescence collected during 405 nm illumination re-binned to 100 Hz."
    heap = GlobalHeap(w, ["FiberPhotometryResponseSeries", "ndx-fiber-photometry", description, iso,
                          "no comments", "n.a.", "V", "seconds"])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731

    def series(values: list[list[float]], desc: str, mut: str) -> int:
        data = photometry_data(w, values, [vstr("unit", "V" if mut == "unit" else "n.a."),
                                           f64_attr("conversion", 1.0), f64_attr("offset", 0.0),
                                           f64_attr("resolution", -1.0)], mutate=mut)
        start = scalar_f64(w, 0.0, [f64_attr("rate", 1000.0 if mut == "rate" else 100.0), vstr("unit", "seconds")])
        region = scalar_f64(w, 0.0, [])
        members = [("data", data), ("starting_time", start), ("fiber_photometry_table_region", region)]
        if mut == "extra_member":
            members.append(("timestamps", scalar_f64(w, 0.0, [])))
        return group_header(w, members, [vstr("neurodata_type", "FiberPhotometryResponseSeries"),
                                         vstr("namespace", "ndx-fiber-photometry"), vstr("description", desc),
                                         vstr("comments", "no comments")])

    decoy = series([[v * 0.5 for v in t] for t in traces], iso, "")
    entries = [("FiberPhotometryResponseSeriesIsosbestic", decoy)]
    if mutate != "no_series":
        entries.append(("FiberPhotometryResponseSeries", series(traces, description, mutate)))
    acquisition = group_header(w, entries)
    root_btree, root_heap = group(w, [("acquisition", acquisition)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf)


def pins_of(payload: bytes) -> dict:
    try:
        layout = A.read_layout(H.H5File(payload))
    except ValueError:
        return {}
    return {k: layout[k] for k in ("rows", "n_fibers", "chunk_address", "chunk_stored_bytes")}


def materialize(payload: bytes, download_dir: Path, pins: dict, name: str = "test", cohort: str = "Anxa",
                skip: frozenset[int] = frozenset()) -> dict:
    """Lay the file out as download.sh would: meta/blk_*.bin plus the single chunk file."""
    pin = {"order": 1, "cohort": cohort, "subject": f"{cohort}-T001",
           "asset_id": "00000000-0000-0000-0000-" + hashlib.sha256(name.encode()).hexdigest()[:12],
           "path": f"sub-{cohort}-T001/sub-{cohort}-T001_ses-20220101-{name}.nwb",
           "session_label": f"sub-{cohort}-T001_ses-20220101-{name}", "blob_id": "x", "size_bytes": len(payload),
           "dandi_etag": "x", "sha256": "x", "content_url": "https://example.invalid/x", "meta_blocks": [0], **pins}
    meta = A.session_dir(download_dir, pin) / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), A.BLOCK_SIZE)):
        if number not in skip:
            (meta / f"blk_{number:06d}.bin").write_bytes(payload[start : start + A.BLOCK_SIZE])
    a = pin["chunk_address"]
    A.chunk_path(download_dir, pin).write_bytes(payload[a : a + pin["chunk_stored_bytes"]])
    return pin


def strs(pin: dict) -> dict[str, str]:
    return {k: (",".join(map(str, v)) if isinstance(v, list) else str(v)) for k, v in pin.items()}


def expect_failure(label: str, payload: bytes, pins: dict) -> None:
    with tempfile.TemporaryDirectory(prefix="fp_selftest_") as tmp:
        root = Path(tmp)
        pin = materialize(payload, root, pins)
        failures = []
        try:
            _, _, traces = A.decode_session(root, pin)
            for t in traces:
                A.trace_stats(t)
        except (ValueError, H.MissingBlock) as exc:
            failures.append(f"build:{str(exc)[:60]}")
        try:
            traces, _ = V.independent_decode(root, strs(pin))
            for t in traces:
                V.policy(t)
        except (V.VerifyError, ValueError, H.MissingBlock) as exc:
            failures.append(f"verify:{str(exc)[:60]}")
    if len(failures) != 2:
        raise SystemExit(f"selftest FAILED: corrupted case {label!r} accepted by a decode path ({failures})")
    print(f"selftest reject_ok case={label}")


def stats_agree(a: dict, b: dict) -> bool:
    mapping = {"finite_min": "min", "finite_max": "max"}
    return all(a[k] == b[mapping.get(k, k)] for k in a if k not in ("quality", "finite_count"))


def end_to_end() -> None:
    base2 = synthetic_traces(2, seed=1)
    base1 = synthetic_traces(1, seed=2)
    flat = synthetic_traces(2, seed=3)
    flat[1] = [0.5] * N
    nan_heavy = synthetic_traces(1, seed=4)
    nan_heavy[0][: int(0.4 * N)] = [NAN] * int(0.4 * N)
    cases = [("a", "Anxa", base2), ("b", "Calb", base1), ("c", "Dat", base1), ("d", "Raldh", flat),
             ("e", "VGlut", nan_heavy)]
    want_kept = ["a_fiber0", "a_fiber1", "b_fiber0", "d_fiber0"]
    want_dropped = {"c_fiber0": "duplicate", "d_fiber1": "degenerate", "e_fiber0": "degenerate"}
    with tempfile.TemporaryDirectory(prefix="fp_selftest_") as tmp:
        data_root = Path(tmp) / "data"
        recipe = Path(tmp) / "recipe"
        recipe.mkdir()
        download_dir = data_root / "downloads" / A.DATASET_ID
        pins = []
        for order, (name, cohort, traces) in enumerate(cases, 1):
            payload = make_file(len(traces), traces=traces)
            pin = materialize(payload, download_dir, pins_of(payload), name=name, cohort=cohort)
            pin["order"] = order
            pins.append(pin)
        lines = ["\t".join(A.PIN_FIELDS)] + ["\t".join(strs(p)[k] for k in A.PIN_FIELDS) for p in pins]
        (recipe / "sessions.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        A.build(data_root, recipe)
        result = V.verify_outputs(data_root, recipe, check_manifest=False)
        rows = [json.loads(x) for x in (data_root / "index" / A.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        kept = [r["sample_path"].rsplit("ses-20220101-", 1)[1][:-4] for r in rows]
        stats = json.loads((data_root / "filtered" / A.DATASET_ID / "ingest_stats.json").read_text())
        dropped = {d["sample"].rsplit("ses-20220101-", 1)[1]: d["reason"].split(":")[0] for d in stats["dropped"]}
        if kept != want_kept or dropped != want_dropped or result["samples"] != 4:
            raise SystemExit(f"selftest FAILED: end-to-end kept={kept} dropped={dropped}")
        if any(r["nan_count"] != 1 + TAIL or r["trailing_nan_run"] != TAIL or r["interior_nan_count"] != 1
               for r in rows):
            raise SystemExit("selftest FAILED: NaN bookkeeping")
    print(f"selftest end_to_end_ok kept={len(want_kept)} dropped={sorted(want_dropped)}")


def main() -> int:
    good: dict[int, dict] = {}
    for fibers in (1, 2):
        traces = synthetic_traces(fibers)
        expected = [struct.pack(f"<{N}d", *t) for t in traces]
        payload = make_file(fibers)
        pins = pins_of(payload)
        good[fibers] = pins
        if pins["rows"] != N or pins["n_fibers"] != fibers:
            raise SystemExit(f"selftest FAILED: layout {pins}")
        with tempfile.TemporaryDirectory(prefix="fp_selftest_") as tmp:
            root = Path(tmp)
            pin = materialize(payload, root, pins, skip=frozenset({0}))
            try:
                A.session_layout(root, pin)
            except H.MissingBlock as missing:
                print(f"selftest missing_block_ok fibers={fibers} block={missing.index}")
            else:
                raise SystemExit("selftest FAILED: missing superblock block was not reported")
        with tempfile.TemporaryDirectory(prefix="fp_selftest_") as tmp:
            root = Path(tmp)
            pin = materialize(payload, root, pins)
            _, _, traces_b = A.decode_session(root, pin)
            traces_v, t0 = V.independent_decode(root, strs(pin))
            if traces_b != expected or traces_v != expected or t0 != 0.0:
                raise SystemExit(f"selftest FAILED: fibers={fibers} decoded bytes differ from the synthetic source")
            for t in traces_b:
                sb = A.trace_stats(t)
                sv, reasons = V.policy(t)
                if not stats_agree(sb, sv) or sb["quality"] != "ok" or reasons:
                    raise SystemExit(f"selftest FAILED: stats disagree {sb} {sv} {reasons}")
                if sb["nan_count"] != TAIL + 1 or sb["trailing_nan_run"] != TAIL:
                    raise SystemExit(f"selftest FAILED: NaN count {sb}")
        print(f"selftest decode_ok fibers={fibers} rows={N} distinct={sb['distinct_finite_values']} "
              f"f32_exact={sb['float32_exact_values']}")
    for fibers, case in ((2, "shuffle"), (1, "deflate_level"), (2, "two_chunks"), (1, "f32_dtype"), (2, "unit"),
                         (1, "description"), (2, "rate"), (1, "extra_member"), (2, "no_series"),
                         (1, "filter_mask"), (2, "truncated_deflate"), (2, "three_cols"), (1, "inf"),
                         (2, "snan"), (2, "out_of_range")):
        bad = make_file(fibers, case)
        expect_failure(f"{case}/fibers{fibers}", bad, pins_of(bad) or good[fibers])
    payload = make_file(2)
    expect_failure("bad_signature", b"\0" + payload[1:], good[2])
    expect_failure("pin_rows", payload, {**good[2], "rows": N + 1})
    end_to_end()
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
