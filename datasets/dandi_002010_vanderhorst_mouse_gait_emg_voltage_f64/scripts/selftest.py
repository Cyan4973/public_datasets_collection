#!/usr/bin/env python3
"""Synthetic self-test of both decode paths (emg.py build path, verify_emg.py verify path).

Writes small DANDI:002010-like NWB/HDF5 files byte by byte (writer helpers adapted from the accepted
dandi_001211_mouse_body_accelerometer_voltage_lattice_f64 selftest): superblock v0, v1 object headers with a
continuation block, symbol-table groups, variable-length strings in a global heap, and
  /acquisition/ElectricalSeries/{data, electrodes, starting_time}
      data: (N, cols) H5T_IEEE_F64LE chunked (C, cols) behind a two-level v1 chunk B-tree, filter pipeline
            [deflate level 3, shuffle element 8] in that order, i.e. stored = shuffle8(deflate(raw)), the
            DANDI:002010 layout (stored chunk lengths are not multiples of 8, so the shuffle remainder matters);
      starting_time: scalar float64 0.0 with rate 5000.0 / seconds;
  /general/extracellular_ephys/electrodes/{location, filtering} variable-length string columns;
  /intervals/bout_intervals placeholder.
Values are float64(shortest float32 decimal of k * 10 / 32768) for pseudo-random EMG-like ADC codes k.
RUN_ROWS is lowered in both modules so the leading run spans several chunks and is clipped inside one.
Checks: shuffle remainder handling, bit-exact column recovery by both paths for two 3-column files with
different electrode orders, MissingBlock on an absent block, rejection of 8 corrupted layouts plus a
2-column file and a foreign chunk geometry, and
lattice / flatline verdicts that agree between the two paths.
"""

from __future__ import annotations

import array
import math
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emg as E  # noqa: E402
import nwb_hdf5 as H  # noqa: E402
import verify_emg as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
RUN = 2500
CHUNK = 1000
E.RUN_ROWS = RUN
V.RUN_ROWS = RUN
E.CHUNK_ROWS = CHUNK


def shuffle(buf: bytes, element: int = 8) -> bytes:
    """Reference HDF5 shuffle (H5Z_filter_shuffle forward): byte planes, remainder appended unchanged."""
    n = len(buf) // element
    return b"".join(buf[b: n * element: element] for b in range(element)) + buf[n * element:]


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
        """Unaligned append: h5py/HDF5 packs consecutive chunks back to back."""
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


def chunked(w: Writer, flat: list[float], rows: int, cols: int, chunk: int, attrs: list[bytes], mutate: str) -> int:
    starts = list(range(0, rows, chunk))
    if mutate == "missing_chunk":
        starts = starts[:1] + starts[2:]
    dtype, code, element = (F32LE, "f", 4) if mutate == "f32_dtype" else (H.H5T_IEEE_F64LE, "d", 8)
    keys = []
    for start in starts:
        part = flat[start * cols:(start + chunk) * cols]
        part += [0.0] * (chunk * cols - len(part))
        raw = struct.pack(f"<{len(part)}{code}", *part)
        compressed = zlib.compress(raw, 3)
        stored = zlib.compress(shuffle(raw, element), 3) if mutate == "shuffle_first" else shuffle(compressed, element)
        if not keys:
            w.add(b"")  # align the first chunk only
        address = w.append(stored)
        if mutate == "gap" and start == 0:
            w.append(b"\0" * 64)
        mask = 1 if mutate == "filter_mask" and start == chunk else 0
        keys.append((struct.pack("<IIQQQ", len(stored), mask, start, 0, 0), address))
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
    dataspace = struct.pack("<BBBB4xQQ", 1, 2, 0, 0, rows, cols)
    layout = struct.pack("<BBBQIII", 3, 2, 3, btree, chunk, cols, element)
    level = 4 if mutate == "deflate_level" else 3
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)
    shuf = struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0)
    filters = [shuf, deflate] if mutate == "shuffle_first" else [deflate, shuf]
    pipeline = struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, pipeline)] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=2)


def emg_codes(rows: int, seed: int) -> list[int]:
    rng = random.Random(seed)
    out, burst = [], 0
    for i in range(rows):
        if burst == 0 and rng.random() < 0.004:
            burst = rng.randint(100, 400)
        amp = 900 if burst else 25
        burst = max(0, burst - 1)
        out.append(max(-32768, min(32767, int(rng.gauss(0, amp)))))
    return out


def make_file(locations: list[str], rows: int, chunk: int, mutate: str = "", seed: int = 1) -> tuple[bytes, list[list[float]]]:
    cols = len(locations)
    columns = [[E.lattice_value(k) for k in emg_codes(rows, seed + c)] if loc != "empty" else [0.0] * rows
               for c, loc in enumerate(locations)]
    flat = [columns[c][r] for r in range(rows) for c in range(cols)]
    w = Writer()
    filtering = ["band pass 100-10k" if loc != "empty" else "unknown" for loc in locations]
    heap = GlobalHeap(w, ["ElectricalSeries", "core", "all electrodes", "no comments", "seconds",
                          "mV" if mutate == "unit" else "volts"] + locations + filtering)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    data = chunked(w, flat, rows, cols, chunk,
                   [vstr("unit", "mV" if mutate == "unit" else "volts"), f64_attr("conversion", 1.0),
                    f64_attr("offset", 0.0), f64_attr("resolution", -1.0)], mutate)
    start = contiguous(w, (), H.H5T_IEEE_F64LE, struct.pack("<d", 0.0),
                       [f64_attr("rate", 1000.0 if mutate == "rate" else 5000.0), vstr("unit", "seconds")])
    region = contiguous(w, (cols,), bytes.fromhex("10080000040000000000200000000000"),
                        struct.pack(f"<{cols}i", *range(cols)))
    es = group_header(w, [("data", data), ("electrodes", region), ("starting_time", start)],
                      [vstr("neurodata_type", "ElectricalSeries"), vstr("namespace", "core"),
                       vstr("description", "all electrodes"), vstr("comments", "no comments")])
    acquisition = group_header(w, [("ElectricalSeries", es)])
    location = contiguous(w, (cols,), VLEN_STR, b"".join(heap.ref(t) for t in locations))
    filt = contiguous(w, (cols,), VLEN_STR, b"".join(heap.ref(t) for t in filtering))
    electrodes = group_header(w, [("filtering", filt), ("location", location)])
    ephys = group_header(w, [("electrodes", electrodes)])
    general = group_header(w, [("extracellular_ephys", ephys)])
    bouts = contiguous(w, (2,), H.H5T_IEEE_F64LE, struct.pack("<2d", 1.0, 2.0))
    intervals = group_header(w, [("bout_intervals", bouts)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("general", general), ("intervals", intervals)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), columns


def materialize(payload: bytes, root: Path, subject: str, skip: set[int] = frozenset()) -> dict[str, object]:
    session: dict[str, object] = {"subject": subject, "size_bytes": len(payload)}
    meta = E.session_dir(root, session) / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), E.BLOCK_SIZE)):
        if number not in skip:
            (meta / f"blk_{number:06d}.bin").write_bytes(payload[start:start + E.BLOCK_SIZE])
    return session


def expect_layout_failure(label: str, payload: bytes) -> None:
    try:
        E.read_layout(H.H5File(payload))
    except ValueError:
        return
    raise AssertionError(f"build path accepted corrupted file: {label}")


def main() -> int:
    # 1. shuffle remainder handling (stored deflate streams have arbitrary lengths)
    rng = random.Random(2010)
    for length in list(range(0, 41)) + [rng.randint(100, 5000) for _ in range(20)]:
        buf = bytes(rng.getrandbits(8) for _ in range(length))
        shuffled = shuffle(buf)
        assert E.unshuffle(shuffled) == buf, length
        assert V.plane_unshuffle(shuffled) == buf, length
        if length % 8 and length > 8:
            assert shuffled[-(length % 8):] == buf[-(length % 8):]
    # 2. both paths recover every column bit for bit (3 columns permuted, and TA_L + empty)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cases = [(["GCN_L", "TA_R", "TA_L"], 7003, CHUNK, "perm_a"), (["TA_L", "GCN_L", "TA_R"], 6001, CHUNK, "perm_b")]
        for locations, rows, chunk, subject in cases:
            payload, columns = make_file(locations, rows, chunk, seed=len(locations))
            session = materialize(payload, root, subject)
            layout = E.read_layout(E.open_session(root, session))
            assert layout["locations"] == locations and layout["cols"] == len(locations)
            assert layout["rows"] == rows and layout["chunk_rows"] == chunk
            assert layout["lead_chunks"] == -(-RUN // chunk) and layout["starting_time"] == 0.0
            session.update({k: layout[k] for k in ("rows", "cols", "chunk_rows", "n_chunks", "data_btree",
                                                    "locations", "filtering", "lead_chunks", "lead_start",
                                                    "lead_end", "lead_stored_bytes")})
            pins = [{**c, "sha256": ""} for c in layout["lead_plan"]]
            E.check_layout(layout, session, pins)
            E.run_path(root, session).write_bytes(payload[layout["lead_start"]: layout["lead_end"] + 1])
            values, _ = E.decode_session(root, session, pins)
            cols = len(locations)
            mapping = E.series_columns(session)
            assert mapping == {"tibialis_anterior_left": locations.index("TA_L"),
                               "gastrocnemius_left": locations.index("GCN_L")}
            vsession = {k: str(v) if not isinstance(v, list) else ",".join(v) for k, v in session.items()}
            vlayout = V.walk(H.H5File(payload), vsession)
            assert vlayout["locations"] == locations
            vvalues: list[float] = []
            for c in layout["lead_plan"]:
                stored = payload[c["address"]: c["address"] + c["stored_bytes"]]
                vvalues.extend(V.decode_chunk(stored, chunk, cols))
            del vvalues[RUN * cols:]
            for k in range(cols):
                want = array.array("d", columns[k][:RUN]).tobytes()
                assert values[k::cols].tobytes() == want, (subject, k)
                assert struct.pack(f"<{RUN}d", *vvalues[k::cols]) == want, (subject, k)
                stats = E.column_stats(values[k::cols])
                assert stats["off_lattice_values"] == 0 and stats["distinct_values"] >= 16
                assert all(V.on_lattice(x) for x in set(vvalues[k::cols]))
            # an absent metadata block surfaces as MissingBlock (download.sh then fetches it)
            gap = materialize(payload, root / "gap", subject, skip={0})
            try:
                E.read_layout(E.open_session(root / "gap", gap))
                raise AssertionError("missing block not reported")
            except H.MissingBlock as exc:
                assert exc.index == 0
        # 3. corrupted layouts are rejected
        for mutate in ("shuffle_first", "deflate_level", "unit", "rate", "f32_dtype", "missing_chunk",
                       "filter_mask", "gap"):
            payload, _ = make_file(["TA_L", "GCN_L", "TA_R"], 7003, CHUNK, mutate=mutate)
            expect_layout_failure(mutate, payload)
        # the 2-electrode export (sub-0587/0588/0778-like: TA_L + empty, (C, 2) chunks) and a foreign chunk
        # geometry are outside the cohort
        expect_layout_failure("two_columns", make_file(["TA_L", "empty"], 6001, CHUNK)[0])
        expect_layout_failure("chunk_rows", make_file(["TA_L", "GCN_L", "TA_R"], 6001, 1500)[0])
    # 4. lattice / policy verdicts agree between the paths
    codes = [rng.randint(-32768, 32767) for _ in range(4000)] + [0, 1, -1, 32767, -32768, 160, 2]
    for k in codes:
        x = E.lattice_value(k)
        assert V.on_lattice(x), k
        assert round(x * 3.2768e3) == k
        v32 = k * 10 / 32768
        six = float("%.6g" % v32)  # the sub-0576 rounding regime
        widened = v32  # an f32-widened export (float32 value cast to float64)
        for bad in (six, widened):
            if bad != x:
                assert not V.on_lattice(bad), (k, bad)
                assert E.column_stats(array.array("d", [bad] * 20 + [x]))["off_lattice_values"] == 20
    assert not V.on_lattice(math.nan) and not V.on_lattice(10.0000001) and not V.on_lattice(-10.0003052)
    try:
        E.column_stats(array.array("d", [0.0, math.inf]))
        raise AssertionError("non-finite value accepted")
    except E.PolicyError:
        pass
    flat = E.column_stats(array.array("d", [E.lattice_value(3)] * 90 + [E.lattice_value(k) for k in range(10)]))
    assert flat["mode_share"] > E.FLATLINE_MODE_SHARE and flat["distinct_values"] < E.FLATLINE_MIN_DISTINCT
    print("selftest ok: shuffle remainder, 2 electrode orders x 2 decode paths bit-exact, MissingBlock, "
          "10 corruptions rejected, lattice verdicts agree on 4007 codes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
