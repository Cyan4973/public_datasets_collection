#!/usr/bin/env python3
"""Synthetic self-test of both decode paths (lfp.py build path, verify_lfp.py verify path).

Writes small DANDI:001044-like NWB/HDF5 files byte by byte (writer helpers adapted from the accepted
dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64 selftest): superblock v0, v1 object headers with a
continuation block, symbol-table groups, variable-length strings in a global heap, and
  /acquisition/<rat>_<y>_<m>_<d>-<kind><n>/{data, electrodes, starting_time}  (2-3 segments per file)
      data: (ROWS, 12) H5T_IEEE_F64LE chunked (ROWS, 1) behind a two-level v1 chunk B-tree, filter pipeline
            [deflate level 4] only, the DANDI:001044 layout; every column has its own values;
      electrodes: int64 DynamicTableRegion 0..11; starting_time: scalar float64 with rate 1000.0 / seconds;
  /general/extracellular_ephys/electrodes/{group_name, label, id} and the R_CA1 ElectrodeGroup.
Values are k * 0.195 (IEEE double product) for pseudo-random LFP-like Intan codes k. ROWS is lowered in both
modules. Checks: bit-exact R_CA1 column recovery by both paths for a 'non' file and an 'ictal' file that also
holds a 'small' segment (the '<kind>1' segment is selected, never 'small'), MissingBlock on an absent block,
rejection of 14 corrupted layouts, lattice / policy verdicts that agree between the two paths, and the
shifted-overlap rule (B[:m] == A[off:off+m] dropped, an unrelated sample kept) in both implementations.
"""

from __future__ import annotations

import array
import math
import random
import struct
import sys
import tempfile
import zlib
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lfp as L  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_lfp as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
ROWS = 2000
L.ROWS = ROWS
V.ROWS = ROWS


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

    def append(self, data: bytes) -> int:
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


def group(w: Writer, entries: list[tuple[str, int]]) -> tuple[int, int]:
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
    return w.add(node + struct.pack("<QQQ", 0, child, offsets[entries[-1][0]])), heap


def group_header(w: Writer, entries: list[tuple[str, int]], attrs: list[bytes] = ()) -> int:
    btree, heap = group(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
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


def contiguous(w: Writer, dims: tuple[int, ...], dtype: bytes, data: bytes, attrs: list[bytes] = ()) -> int:
    address = w.add(data)
    if dims:
        space = struct.pack("<BBBB4x", 1, len(dims), 0, 0) + b"".join(struct.pack("<Q", d) for d in dims)
    else:
        space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    msgs = [(H.MSG_DATASPACE, space), (H.MSG_DATATYPE, dtype),
            (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, address, len(data)))] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs)


def chunked(w: Writer, columns: list[list[float]], attrs: list[bytes], mutate: str) -> int:
    rows, cols = len(columns[0]), len(columns)
    chunk_rows = rows // 2 if mutate == "chunk_rows" else rows
    dtype, code, element = (F32LE, "f", 4) if mutate == "f32_dtype" else (H.H5T_IEEE_F64LE, "d", 8)
    keys = []
    level = 3 if mutate == "deflate_level" else 4
    for c in range(cols):
        if mutate == "missing_chunk" and c == 5:
            continue
        for r0 in range(0, rows, chunk_rows):
            raw = struct.pack(f"<{chunk_rows}{code}", *columns[c][r0:r0 + chunk_rows])
            stored = zlib.compress(raw, level)
            if not keys:
                w.add(b"")
            address = w.append(stored)
            mask = 1 if mutate == "filter_mask" and c == L.COLUMN else 0
            keys.append((struct.pack("<IIQQQ", len(stored), mask, r0, c, 0), address))
    end_key = struct.pack("<IIQQQ", 0, 0, rows, cols, 0)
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
    dataspace = struct.pack("<BBBB4xQQ", 1, 2, 0, 0, rows, cols)
    layout = struct.pack("<BBBQIII", 3, 2, 3, btree, chunk_rows, 1, element)
    filters = [struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)]
    if mutate == "shuffle":
        filters.insert(0, struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0))
    pipeline = struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, pipeline)] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=2)


def lfp_codes(rows: int, seed: int) -> list[int]:
    rng = random.Random(seed)
    phase = rng.random() * 6.28
    return [int(1500 * math.sin(phase + i / 7.0) + rng.gauss(0, 900)) for i in range(rows)]


def make_file(prefix: str, segments: list[str], mutate: str = "", seed: int = 1):
    """Return (payload, {segment: columns})."""
    w = Writer()
    names = list(L.GROUP_NAMES)
    if mutate == "group_swap":
        names[2], names[3] = names[3], names[2]
    labels = [f"{n}-electrode{i + 1}" for i, n in enumerate(L.GROUP_NAMES)]
    if mutate == "label":
        labels[2] = "R_CA1-electrode9"
    unit = "mV" if mutate == "unit" else "microvolts"
    heap = GlobalHeap(w, ["ElectricalSeries", "core", "seconds", unit, "ElectrodeGroup", "R_CA1"] + names + labels)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    i64 = L.H5T_STD_I64LE
    content = {}
    seg_entries = []
    for number, segment in enumerate(segments):
        columns = [[k * 0.195 for k in lfp_codes(ROWS, seed * 100 + number * 20 + c)] for c in range(L.COLS)]
        content[segment] = columns
        data = chunked(w, columns, [vstr("unit", unit), f64_attr("conversion", 1.0), f64_attr("offset", 0.0),
                                    f64_attr("resolution", -1.0)], mutate)
        start = contiguous(w, (), H.H5T_IEEE_F64LE, struct.pack("<d", 0.0),
                           [f64_attr("rate", 500.0 if mutate == "rate" else 1000.0), vstr("unit", "seconds")])
        region_values = list(range(L.COLS))
        if mutate == "region":
            region_values[2], region_values[3] = 3, 2
        region = contiguous(w, (L.COLS,), i64, struct.pack(f"<{L.COLS}q", *region_values))
        es = group_header(w, [("data", data), ("electrodes", region), ("starting_time", start)],
                          [vstr("neurodata_type", "ElectricalSeries"), vstr("namespace", "core")])
        seg_entries.append((f"{prefix}-{segment}", es))
    acquisition = group_header(w, seg_entries)
    gname = contiguous(w, (L.COLS,), VLEN_STR, b"".join(heap.ref(t) for t in names))
    label = contiguous(w, (L.COLS,), VLEN_STR, b"".join(heap.ref(t) for t in labels))
    ids = contiguous(w, (L.COLS,), i64, struct.pack(f"<{L.COLS}q", *range(L.COLS)))
    electrodes = group_header(w, [("group_name", gname), ("id", ids), ("label", label)])
    device = contiguous(w, (), H.H5T_IEEE_F64LE, struct.pack("<d", 1.0))
    ca1 = group_header(w, [("device", device)], [vstr("neurodata_type", "ElectrodeGroup"), vstr("location", "R_CA1")])
    ephys = group_header(w, [("R_CA1", ca1), ("electrodes", electrodes)])
    general = group_header(w, [("extracellular_ephys", ephys)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("general", general)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), content


def materialize(payload: bytes, root: Path, asset_id: str, skip: frozenset = frozenset()) -> dict[str, object]:
    session: dict[str, object] = {"asset_id": asset_id, "size_bytes": len(payload)}
    meta = L.session_dir(root, session) / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), L.BLOCK_SIZE)):
        if number not in skip:
            (meta / f"blk_{number:06d}.bin").write_bytes(payload[start:start + L.BLOCK_SIZE])
    return session


def expect_layout_failure(label: str, payload: bytes, path: str) -> None:
    try:
        L.read_layout(H.H5File(payload), path)
    except ValueError:
        return
    raise AssertionError(f"build path accepted corrupted file: {label}")


NON_PATH = "sub-RatB6/sub-RatB6_ses-20230522-non_ecephys.nwb"
ICTAL_PATH = "sub-RatC13/sub-RatC13_ses-20231106-ictal2_ecephys.nwb"


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # 1. both paths recover the R_CA1 column bit for bit; the '<kind>1' segment is selected
        cases = [("B6_2023_5_22", ["non2", "non1"], NON_PATH, "non1", "a1"),
                 ("C13_2023_11_6", ["small1", "ictal1", "ictal2"], ICTAL_PATH, "ictal1", "a2")]
        for prefix, segments, path, first, asset in cases:
            payload, content = make_file(prefix, segments, seed=len(segments))
            session = materialize(payload, root, asset)
            layout = L.read_layout(L.open_session(root, session), path)
            assert layout["segment"] == f"{prefix}-{first}" and layout["n_segments"] == len(segments), layout
            parts = L.path_parts(path)
            session.update({"path": path, "subject": parts["subject"], "session": parts["session"],
                            "chunk_sha256": "",
                            **{k: layout[k] for k in ("segment", "n_segments", "data_btree", "chunk_address",
                                                      "chunk_stored_bytes")}})
            L.check_layout(layout, session)
            stored = payload[layout["chunk_address"]: layout["chunk_address"] + layout["chunk_stored_bytes"]]
            L.chunk_path(root, session).write_bytes(stored)
            values, _sha = L.decode_session(root, session)
            want = array.array("d", content[first][L.COLUMN]).tobytes()
            assert values.tobytes() == want, path
            vsession = {k: str(v) for k, v in session.items()}
            got = V.walk(H.H5File(payload), vsession)
            assert got == {k: layout[k] for k in got}, (got, layout)
            assert V.decode_chunk(stored) == want
            stats = L.column_stats(values)
            assert stats["off_lattice_values"] == 0 and stats["distinct_values"] >= 1000, stats
            assert not L.drop_reasons(stats), L.drop_reasons(stats)
            assert V.keep(V.stats(want)) and V.stats(want)["off"] == 0
            gap = materialize(payload, root / "gap", asset, skip=frozenset({0}))
            try:
                L.read_layout(L.open_session(root / "gap", gap), path)
                raise AssertionError("missing block not reported")
            except H.MissingBlock as exc:
                assert exc.index == 0
        # 2. corrupted layouts are rejected
        corruptions = ("unit", "rate", "deflate_level", "shuffle", "f32_dtype", "chunk_rows", "group_swap",
                       "label", "missing_chunk", "filter_mask", "region")
        for mutate in corruptions:
            expect_layout_failure(mutate, make_file("B6_2023_5_22", ["non1", "non2"], mutate)[0], NON_PATH)
        expect_layout_failure("only_small", make_file("C13_2023_11_6", ["small1"])[0], ICTAL_PATH)
        expect_layout_failure("wrong_date", make_file("B6_2023_5_21", ["non1", "non2"])[0], NON_PATH)
        expect_layout_failure("numbering", make_file("B6_2023_5_22", ["non1", "non3"])[0], NON_PATH)
    # 3. lattice / policy verdicts agree between the paths
    rng = random.Random(1044)
    codes = [rng.randint(-32768, 32767) for _ in range(5000)] + [0, 1, -1, 32767, -32768]
    decimal_differs = 0
    for k in codes:
        x = k * 0.195
        assert V.on_lattice(x), k
        assert round(x / L.STEP) * L.STEP == x
        correctly_rounded = float(Fraction(k) * Fraction(195, 1000))
        for bad in (correctly_rounded, math.nextafter(x, math.inf), struct.unpack("<f", struct.pack("<f", x))[0]):
            if bad != x:
                decimal_differs += bad == correctly_rounded
                assert not V.on_lattice(bad), (k, bad)
                assert L.column_stats(array.array("d", [bad] * 3 + [x]))["off_lattice_values"] == 3, (k, bad)
    assert decimal_differs > 100, decimal_differs
    assert not V.on_lattice(math.nan) and not V.on_lattice(math.inf)
    try:
        L.column_stats(array.array("d", [0.0, math.inf]))
        raise AssertionError("non-finite value accepted")
    except L.PolicyError:
        pass
    flat = [0.195 * 7] * 1700 + [k * 0.195 for k in range(300)]
    s = L.column_stats(array.array("d", flat))
    assert any("flat" in r for r in L.drop_reasons(s)) and any("distinct" in r for r in L.drop_reasons(s))
    assert not V.keep(V.stats(struct.pack(f"<{ROWS}d", *flat)))
    widened = [struct.unpack("<f", struct.pack("<f", k * 0.195))[0] for k in lfp_codes(ROWS, 9)]
    s = L.column_stats(array.array("d", widened))
    assert s["f32_exact_fraction"] == 1.0 and L.drop_reasons(s)
    assert not V.keep(V.stats(struct.pack(f"<{ROWS}d", *widened)))
    # 4. shifted-overlap rule: B[:m] == A[off:off + m] with a different remainder is dropped by both paths,
    #    an unrelated sample C is kept by both
    off, m = 400, 1500
    a_codes = lfp_codes(ROWS, 21)
    b_codes = a_codes[off:off + m] + lfp_codes(ROWS - m, 22)
    c_codes = lfp_codes(ROWS, 23)
    a, b, c = ([k * 0.195 for k in codes] for codes in (a_codes, b_codes, c_codes))
    a_anchors = L.overlap_anchors(array.array("d", a))
    assert len(a_anchors) >= 5, len(a_anchors)
    kept = [("A", a_anchors)]
    reason = L.overlap_reason(L.overlap_anchors(array.array("d", b)), kept)
    assert reason and reason.startswith("overlaps A:") and f"dominant offset {-off} " in reason, reason
    assert L.overlap_reason(L.overlap_anchors(array.array("d", c)), kept) is None
    a_raw, b_raw, c_raw = (struct.pack(f"<{ROWS}d", *x) for x in (a, b, c))
    v_kept = [("A", a_raw, V.v_anchors(a_raw))]
    note = V.v_overlap(b_raw, V.v_anchors(b_raw), v_kept)
    assert note and f"offset {-off}," in note and f"run {m}" in note, note
    assert V.v_overlap(c_raw, V.v_anchors(c_raw), v_kept) is None
    print(f"selftest ok: 2 files x 2 decode paths bit-exact ('<kind>1' chosen over 'small'), MissingBlock, "
          f"{len(corruptions) + 3} corruptions rejected, lattice verdicts agree on {len(codes)} codes "
          f"({decimal_differs} correctly-rounded-decimal variants rejected), shifted overlap dropped by both "
          f"paths ({reason.split(': ', 1)[1]}), unrelated sample kept")
    return 0


if __name__ == "__main__":
    sys.exit(main())
