#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny DANDI:000041-like HDF5 file byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), /processing/ecephys with a decoy
SpikeWaveforms1 and the target SpikeWaveforms3 (SpikeEventSeries attributes),
whose `data` is a chunked (rows, 8, 32) H5T_STD_I16LE dataset with a deflate
(level 4) filter, conversion/offset/unit attributes and a v1 raw-data chunk
B-tree of two chunks, the second an HDF5 edge chunk padded with zeros. The file
is exposed through a sparse BlockStore exactly as download.sh caches it.
spk.read_layout and verify_spk.walk must find the same chunks; spk.assemble and
verify_spk.reassemble must rebuild the exact synthetic int16 array;
spk.value_policy and verify_spk.stats must agree; MissingBlock must be
reported for an absent block; and every corrupted variant must be rejected.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import spk as S  # noqa: E402
import verify_spk as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
U16LE = bytes.fromhex("10000000020000000000100000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
SPIKES = 5
CHUNK_ROWS = 3
SHANK = 3
SHANK2 = 5  # second selected shank of the same synthetic file
SPIKES2 = 4
DESC2 = f"waveforms of all spikes detected on shank{SHANK2}, from the .spk.{SHANK2} file, by way of the earlier DANDI file"
BLOCK = 4096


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


def filter_message(filters: list[tuple[int, bytes, tuple[int, ...]]]) -> bytes:
    body = struct.pack("<BB6x", 1, len(filters))
    for fid, name, values in filters:
        name = pad8(name)
        body += struct.pack("<HHHH", fid, len(name), 1, len(values)) + name
        body += struct.pack(f"<{len(values)}I", *values) + (b"\0" * 4 if len(values) % 2 else b"")
    return body


def chunked_dataset(w: Writer, values: list[int], dims: tuple[int, int, int], rows: int, dtype: bytes,
                    attrs: list[bytes], mutate: str) -> tuple[int, list[tuple[int, int, int]], list[bytes]]:
    """(rows, ch, t) chunks along axis 0, edge chunk zero-padded, deflate level 4."""
    n, ch, t = dims
    per_row = ch * t
    raw_chunks, chunk_info = [], []
    for start in range(0, n, rows):
        piece = values[start * per_row : (start + rows) * per_row]
        piece = piece + [0] * (rows * per_row - len(piece))
        if mutate == "dirty_padding" and start + rows > n:
            piece[-1] = 4
        data = struct.pack(f"<{len(piece)}h", *piece)
        comp = zlib.compress(data, 4)
        address = w.add(comp)
        raw_chunks.append(comp)
        chunk_info.append((start, address, len(comp)))
    key_size = 8 + 8 * 4
    node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(chunk_info), UNDEF, UNDEF))
    for start, address, stored in chunk_info:
        node += struct.pack("<II4Q", stored, 0, start, 0, 0, 0) + struct.pack("<Q", address)
    node += struct.pack("<II4Q", 0, 0, n, 0, 0, 0)
    assert len(node) == 24 + len(chunk_info) * (key_size + 8) + key_size
    btree = w.add(bytes(node))
    dataspace = struct.pack("<BBBB4x3Q", 1, 3, 0, 0, n, ch, t)
    layout = struct.pack("<BBBQ4I", 3, 2, 4, btree, rows, ch, t, 2)
    filters = [(1, b"deflate\0", (6 if mutate == "level6" else 4,))]
    if mutate == "shuffle":
        filters.insert(0, (2, b"shuffle\0", (2,)))
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout)]
    if mutate != "unfiltered":
        msgs.append((H.MSG_FILTER, filter_message(filters)))
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=2), chunk_info, raw_chunks


def synthetic_values(lattice: int, mutate: str, channels: int, snippet: int, spikes: int = SPIKES,
                     seed: int = 41) -> list[int]:
    rng = random.Random(seed + lattice)
    out = []
    for spike in range(spikes):
        for c in range(channels):
            for t in range(snippet):
                v = rng.randint(-200, 200) * lattice
                if t == 15:
                    v = -1200 - 4 * c
                if mutate == "late_trough" and t == 15:
                    v = 1200
                if mutate == "late_trough" and t == 28:
                    v = -1600
                out.append(v)
    if mutate == "off_lattice":
        out[777] = 2
    if mutate == "constant":
        out = [-4] * len(out)
    return out


def make_file(lattice: int = 4, mutate: str = "", second: list | None = None):
    """Synthetic NWB-like file; when `second` is a list, a second valid shank array
    (SpikeWaveforms<SHANK2>, SPIKES2 spikes, two chunks) is added to the same file
    and (shank, values, chunk_info, raw_chunks) is appended to `second`."""
    channels = 7 if mutate == "channels7" else 8
    snippet = 31 if mutate == "snippet31" else 32
    values = synthetic_values(lattice, mutate, channels, snippet)
    w = Writer()
    good = f"waveforms of all spikes detected on shank{SHANK}, from the .spk.{SHANK} file"
    description = "waveforms of a template" if mutate == "description" else good
    ndtype = "ElectricalSeries" if mutate == "neurodata_type" else "SpikeEventSeries"
    heap = GlobalHeap(w, [good, "waveforms of a template", "waveforms of all spikes detected on shank1, from the .spk.1 file",
                          "SpikeEventSeries", "ElectricalSeries", "core", "volts", "no comments", "NWBFile", "ProcessingModule", DESC2])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    conversion = 1.0e-6 if mutate == "conversion" else S.CONVERSION
    attrs = [vstr("unit", "volts"), f64("conversion", conversion), f64("offset", 0.0), f64("resolution", -1.0)]
    dtype = U16LE if mutate == "u16" else S.H5T_STD_I16LE
    data, chunk_info, raw_chunks = chunked_dataset(w, values, (SPIKES, channels, snippet), CHUNK_ROWS, dtype, attrs, mutate)
    target = group_header(w, [("data", data)], [vstr("comments", "no comments"), vstr("description", description),
                                                vstr("namespace", "core"), vstr("neurodata_type", ndtype)])
    decoy_values = [8] * (2 * 8 * 32)
    decoy_data, _, _ = chunked_dataset(w, decoy_values, (2, 8, 32), 2, S.H5T_STD_I16LE, attrs, "")
    decoy = group_header(w, [("data", decoy_data)], [
        vstr("description", "waveforms of all spikes detected on shank1, from the .spk.1 file"),
        vstr("namespace", "core"), vstr("neurodata_type", "SpikeEventSeries")])
    ecephys_entries = [("SpikeWaveforms1", decoy), (f"SpikeWaveforms{SHANK}", target)]
    if second is not None:
        values2 = synthetic_values(lattice, "", 8, 32, SPIKES2, seed=97)
        data2, info2, raw2 = chunked_dataset(w, values2, (SPIKES2, 8, 32), CHUNK_ROWS, S.H5T_STD_I16LE, attrs, "")
        target2 = group_header(w, [("data", data2)], [vstr("description", DESC2), vstr("namespace", "core"),
                                                      vstr("neurodata_type", "SpikeEventSeries")])
        ecephys_entries.append((f"SpikeWaveforms{SHANK2}", target2))
        second.append((SHANK2, values2, info2, raw2))
    ecephys = group_header(w, ecephys_entries, [vstr("neurodata_type", "ProcessingModule")])
    processing = group_header(w, [("ecephys", ecephys)])
    root_btree, root_heap = group(w, [("acquisition", processing), ("processing", processing)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                             (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), values, chunk_info, raw_chunks


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def make_row(series: str, chunk_info, description: str) -> dict:
    return {"series": series, "asset_id": "synthetic", "shank": SHANK, "spikes": SPIKES, "chunk_rows": CHUNK_ROWS,
            "chunks": list(chunk_info), "description": description, "label": f"synthetic_shank{SHANK}", "size": 0}


def run(payload: bytes, chunk_info, raw_chunks, series: str, root: Path):
    """Full decode through both paths; returns (spk bytes, spk stats, verify stats)."""
    store_blocks(payload, root / "sessions" / "synthetic" / "meta")
    for index, comp in enumerate(raw_chunks):
        (root / "sessions" / "synthetic" / f"shank{SHANK}_chunk{index:02d}.zlib").write_bytes(comp)
    store = H.BlockStore(root / "sessions" / "synthetic" / "meta", len(payload), BLOCK)
    layout = S.read_layout(H.H5File(store, len(payload)), SHANK, max_chunk_rows=CHUNK_ROWS)
    row = make_row(series, chunk_info, layout["description"])
    row["size"] = len(payload)
    S.check_layout_pins(layout, row)
    walked = V.walk(H.BlockStore(root / "sessions" / "synthetic" / "meta", len(payload), BLOCK), len(payload),
                    SHANK, chunk_limit=CHUNK_ROWS)
    if walked["chunks"] != layout["chunks"] or walked["spikes"] != layout["spikes"]:
        raise ValueError(f"walks disagree: {walked} vs {layout}")
    data, _ = S.assemble(root, row)
    files = [root / "sessions" / "synthetic" / f"shank{SHANK}_chunk{i:02d}.zlib" for i in range(len(chunk_info))]
    if V.reassemble(files, walked) != data:
        raise ValueError("assemble and reassemble disagree")
    a = S.value_policy(data, row)
    b = V.stats(data, 4 if series == "lattice4" else 1)
    return data, a, b


def expect_failure(label: str, payload, chunk_info, raw_chunks, series: str = "lattice4") -> None:
    with tempfile.TemporaryDirectory(prefix="spk_selftest_") as tmp:
        try:
            run(payload, chunk_info, raw_chunks, series, Path(tmp))
        except (ValueError, SystemExit, KeyError, zlib.error) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
            return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def multi_shank_case() -> None:
    """Two selected shanks of one file share one metadata-block cache and one
    session directory; both decode paths must rebuild each array exactly, and
    load_selection must accept two shanks of one asset but reject a repeated
    (asset, shank) pair."""
    second: list = []
    payload, values, chunk_info, raw_chunks = make_file(4, second=second)
    shank2, values2, info2, raw2 = second[0]
    with tempfile.TemporaryDirectory(prefix="spk_selftest_") as tmp:
        root = Path(tmp)
        session = root / "sessions" / "synthetic"
        store_blocks(payload, session / "meta")
        arrays = [(SHANK, values, chunk_info, raw_chunks, SPIKES), (shank2, values2, info2, raw2, SPIKES2)]
        for shank, _, _, raws, _ in arrays:
            for index, comp in enumerate(raws):
                (session / f"shank{shank}_chunk{index:02d}.zlib").write_bytes(comp)
        decoded = []
        for shank, vals, info, _, spikes in arrays:
            store = H.BlockStore(session / "meta", len(payload), BLOCK)
            layout = S.read_layout(H.H5File(store, len(payload)), shank, max_chunk_rows=CHUNK_ROWS)
            row = make_row("lattice4", info, layout["description"])
            row.update(shank=shank, spikes=spikes, size=len(payload), label=f"synthetic_shank{shank}")
            S.check_layout_pins(layout, row)
            walked = V.walk(H.BlockStore(session / "meta", len(payload), BLOCK), len(payload), shank,
                            chunk_limit=CHUNK_ROWS)
            data, _ = S.assemble(root, row)
            files = [session / f"shank{shank}_chunk{i:02d}.zlib" for i in range(len(info))]
            if data != struct.pack(f"<{len(vals)}h", *vals) or V.reassemble(files, walked) != data:
                raise SystemExit(f"selftest FAILED: shank {shank} of the two-shank file decoded wrongly")
            if S.value_policy(data, row) != V.stats(data, 4):
                raise SystemExit(f"selftest FAILED: shank {shank} stats differ")
            decoded.append(data)
        if decoded[0] == decoded[1] or chunk_info[0][1] == info2[0][1]:
            raise SystemExit("selftest FAILED: the two shanks resolved to the same array")
        # load_selection: two shanks of one asset pass, a repeated (asset, shank) fails.
        header = "\t".join(S.SELECTION_FIELDS)
        def line(shank, spikes, info, desc):
            chunks = ";".join(f"{a}:{b}:{c}" for a, b, c in info)
            return "\t".join(map(str, ["lattice4", "synthetic", "p.nwb", "R", "R-1", "00000000-0000-0000-0000-000000000000",
                                       len(payload), "e", "s", shank, spikes, CHUNK_ROWS, len(info), chunks, desc]))
        desc1 = f"waveforms of all spikes detected on shank{SHANK}, from the .spk.{SHANK} file"
        good = [line(SHANK, SPIKES, chunk_info, desc1), line(shank2, SPIKES2, info2, DESC2)]
        saved = (S.MIN_SPIKES, S.MAX_CHUNK_ROWS)
        S.MIN_SPIKES, S.MAX_CHUNK_ROWS = 1, CHUNK_ROWS
        try:
            (root / "selection.tsv").write_text("\n".join([header] + good) + "\n")
            if len(S.load_selection(root)) != 2:
                raise SystemExit("selftest FAILED: two shanks of one asset not loaded")
            (root / "selection.tsv").write_text("\n".join([header] + good + [good[1]]) + "\n")
            try:
                S.load_selection(root)
            except SystemExit as exc:
                print(f"selftest reject_ok case=duplicate_asset_shank reason={str(exc)[:60]!r}")
            else:
                raise SystemExit("selftest FAILED: duplicate (asset, shank) accepted")
        finally:
            S.MIN_SPIKES, S.MAX_CHUNK_ROWS = saved
    print(f"selftest multi_shank_ok shanks={SHANK},{shank2} values={len(values)}+{len(values2)}")


def main() -> int:
    multi_shank_case()
    for lattice, series in ((4, "lattice4"), (1, "lattice1")):
        payload, values, chunk_info, raw_chunks = make_file(lattice)
        if len(chunk_info) != 2:
            raise SystemExit("selftest FAILED: expected two chunks")
        with tempfile.TemporaryDirectory(prefix="spk_selftest_") as tmp:
            root = Path(tmp)
            store_blocks(payload, root / "m", skip={0})
            try:
                S.read_layout(H.H5File(H.BlockStore(root / "m", len(payload), BLOCK), len(payload)), SHANK, CHUNK_ROWS)
            except H.MissingBlock as missing:
                print(f"selftest missing_block_ok block={missing.index}")
            else:
                raise SystemExit("selftest FAILED: missing superblock block was not reported")
            data, a, b = run(payload, chunk_info, raw_chunks, series, root)
        if data != struct.pack(f"<{len(values)}h", *values):
            raise SystemExit("selftest FAILED: decoded bytes differ from the synthetic array")
        if a != b:
            raise SystemExit(f"selftest FAILED: stats differ {a} vs {b}")
        print(f"selftest decode_ok series={series} values={len(values)} min={a['min']} max={a['max']} "
              f"distinct={a['distinct_values']} trough@{a['mean_trough_sample']}")
    # pins: a moved chunk address must be rejected
    payload, values, chunk_info, raw_chunks = make_file(4)
    moved = [(s, addr + 8, n) for s, addr, n in chunk_info]
    with tempfile.TemporaryDirectory(prefix="spk_selftest_") as tmp:
        root = Path(tmp)
        store_blocks(payload, root / "m")
        layout = S.read_layout(H.H5File(H.BlockStore(root / "m", len(payload), BLOCK), len(payload)), SHANK, CHUNK_ROWS)
        row = make_row("lattice4", moved, layout["description"])
        row["size"] = len(payload)
        try:
            S.check_layout_pins(layout, row)
        except ValueError as exc:
            print(f"selftest reject_ok case=moved_pin reason={str(exc)[:60]!r}")
        else:
            raise SystemExit("selftest FAILED: moved chunk pin accepted")
    for case in ("conversion", "u16", "snippet31", "channels7", "shuffle", "level6", "unfiltered", "description",
                 "neurodata_type", "dirty_padding", "off_lattice", "constant", "late_trough"):
        bad, _, bad_info, bad_chunks = make_file(4, case)
        expect_failure(case, bad, bad_info, bad_chunks)
    payload, values, chunk_info, raw_chunks = make_file(4)
    expect_failure("lattice4_as_lattice1", payload, chunk_info, raw_chunks, "lattice1")
    payload1, _, chunk_info1, raw_chunks1 = make_file(1)
    expect_failure("lattice1_as_lattice4", payload1, chunk_info1, raw_chunks1, "lattice4")
    flipped = bytearray(raw_chunks[0])
    flipped[len(flipped) // 2] ^= 0x10
    expect_failure("corrupt_chunk", payload, chunk_info, [bytes(flipped), raw_chunks[1]])
    expect_failure("short_chunk_file", payload, chunk_info, [raw_chunks[0][:-5], raw_chunks[1]])
    expect_failure("bad_eof", payload + b"\0" * 8, chunk_info, raw_chunks)
    # verify_spk.stats must reject the bad value cases on its own
    for case, lattice in (("off_lattice", 4), ("constant", 4), ("late_trough", 4), ("", 1), ("lattice1", 4)):
        vals = synthetic_values(1 if case == "lattice1" else 4, case, 8, 32)
        claimed = 1 if case == "" else lattice
        try:
            V.stats(struct.pack(f"<{len(vals)}h", *vals), claimed)
        except ValueError as exc:
            print(f"selftest verify_reject_ok case={case or 'lattice4_as_lattice1'} reason={str(exc)[:60]!r}")
        else:
            raise SystemExit(f"selftest FAILED: verify_spk.stats accepted {case!r}")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
