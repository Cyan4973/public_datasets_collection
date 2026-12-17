#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the DANDI:002050 decode, build and verify path.

Writes a small Runyan-lab-NWB-like HDF5 file byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (two-level
root B-tree, soft links), a variable-length scalar /identifier, and
/processing/ophys/{Deconvolved/Deconvolved/{data,rois,timestamps},
DfOverF (decoy), ImageSegmentation/PlaneSegmentation/{id,iscell,
paper_neuron_index}}. Deconvolved/data is a [4500 x 70] H5T_IEEE_F64LE matrix
in deflate(4) chunks of [2000, 64] indexed by a two-level v1 chunk B-tree, so
the last row chunk (500 valid rows) and the second column block (6 valid
columns) are HDF5 edge chunks; their padding is filled with a nonzero marker so
that any failure to crop is caught. paper_neuron_index is itself a chunked
deflate vector and interleaves 15 non-cell ROIs (-1).

It runs the real meta-plan (MissingBlock reporting, 4 KiB blocks), inventory,
build and the independent verify_deconv.py against a temporary DATA_DIR,
checks the drop rule on purpose-built columns (all-zero, 2 nonzero of 4500,
5 nonzero, NaN, a -0.01 value, and kept ~1e-17 round-off negatives), checks that a tampered sample and a
truncated chunk are rejected, and that corrupted file variants fail the
structural walk.
"""

from __future__ import annotations

import argparse
import array
import json
import random
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nwb_hdf5 as H  # noqa: E402
import ppc_deconv as P  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I64LE = P.H5T_STD_I64LE
F32LE = H.H5T_IEEE_F32LE
U8 = bytes.fromhex("10000000010000000000080000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
BLOCK = 4096
FRAMES = 4500
CELLS = 70
PAD_MARK = 9.75
IDENT = "11111111-2222-4333-8444-555555555555"
AID = "00000000-0000-0000-0000-000000000001"
NONCELL = {0, 5, 6, 7, 11, 18, 19, 25, 27, 40, 41, 60, 70, 83, 84}  # suite2p ROI rows with iscell = False
DESC = P.DESCRIPTION_PREFIX + ": synthetic."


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


def group(w: Writer, entries: list[tuple[str, int | None]], two_level: bool = False) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])

    def leaf(chunk: list[tuple[str, int | None]]) -> int:
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, address in chunk:
            if address is None:  # soft link: cache type 2
                body += struct.pack("<QQII16s", offsets[name], UNDEF, 2, 0, b"\0" * 16)
            else:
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


def group_header(w: Writer, entries: list[tuple[str, int | None]], attrs: list[bytes] = ()) -> int:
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


def dataspace(shape: tuple[int, ...]) -> bytes:
    return struct.pack("<BBBB4x", 1, len(shape), 0, 0) + struct.pack("<" + "Q" * len(shape), *shape)


def deflate_pipeline(level: int, shuffle: bool = False) -> bytes:
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)
    filters = [deflate]
    if shuffle:
        filters.insert(0, struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", 8, 0))
    return struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)


def contiguous(w: Writer, raw: bytes, shape: tuple[int, ...], dtype: bytes, attrs: list[bytes] = ()) -> int:
    address = w.add(raw)
    msgs = [(H.MSG_DATASPACE, dataspace(shape)), (H.MSG_DATATYPE, pad8(dtype)),
            (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, address, len(raw)))]
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs)


def chunk_btree(w: Writer, keys: list[tuple[int, int, tuple[int, ...], int]], end: tuple[int, ...],
                two_level: bool) -> int:
    """keys: (stored, mask, offsets incl. trailing 0, address); returns the root node address."""
    rank1 = len(end)

    def key(stored: int, mask: int, offsets: tuple[int, ...]) -> bytes:
        return struct.pack("<II" + "Q" * rank1, stored, mask, *offsets)

    def node(level: int, entries: list[tuple[bytes, int]], last: bytes) -> int:
        body = b"TREE" + bytes([1, level]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
        for k, child in entries:
            body += k + struct.pack("<Q", child)
        return w.add(body + last)

    end_key = key(0, 0, end)
    if not two_level or len(keys) < 2:
        return node(0, [(key(s, m, o), a) for s, m, o, a in keys], end_key)
    half = len(keys) // 2
    left = node(0, [(key(s, m, o), a) for s, m, o, a in keys[:half]], key(0, 0, keys[half][2]))
    right = node(0, [(key(s, m, o), a) for s, m, o, a in keys[half:]], end_key)
    return node(1, [(key(*keys[0][:3]), left), (key(*keys[half][:3]), right)], end_key)


def truth_columns() -> list[list[float]]:
    rng = random.Random(2050)

    def sparse(rate: float) -> list[float]:
        return [rng.expovariate(3.0) if rng.random() < rate else 0.0 for _ in range(FRAMES)]

    cols = [sparse(0.07) for _ in range(CELLS)]
    cols[1] = [0.0] * FRAMES                       # all zero -> dropped
    cols[2] = [0.0] * FRAMES
    cols[2][10], cols[2][4400] = 0.3, 0.7          # 2 nonzero: 2000 < 4500 -> dropped
    cols[3] = [0.0] * FRAMES
    for t in (0, 1999, 2000, 4000, 4499):          # 5 nonzero incl. edge rows: 5000 >= 4500 -> kept
        cols[3][t] = 0.125 + t / 1e4
    cols[4][123] = float("nan")                    # non-finite -> dropped
    cols[5][77] = -0.01                            # real negative -> dropped
    cols[6][5] = -2.7755575615628914e-17           # solver round-off -> kept, counted
    cols[6][3000] = -1.3877787807814457e-17
    return cols


def make_file(mutate: str = "") -> bytes:
    w = Writer()
    names = ["RoiResponseSeries", "n.a.", "seconds", IDENT, DESC, "Fluorescence", "DfOverF", "other",
             "PlaneSegmentation", "volts"]
    heap = GlobalHeap(w, names)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64attr = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    ident = object_header(w, [(H.MSG_DATASPACE, struct.pack("<BBBB4x", 1, 0, 0, 0)),
                              (H.MSG_DATATYPE, pad8(VLEN_STR)),
                              (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(heap.ref(IDENT)), 16))])
    cols = truth_columns()
    # Deconvolved/data chunks: full-size [2000, 64] blocks, padding = PAD_MARK.
    crow, ccol = (1000, 64) if mutate == "chunk_shape" else (P.CHUNK_ROWS, P.CHUNK_COLS)
    keys = []
    grid = [(r, c) for r in range(0, FRAMES, crow) for c in range(0, CELLS, ccol)]
    for r0, c0 in grid:
        block = array.array("d", [PAD_MARK] * (crow * ccol))
        for i in range(min(crow, FRAMES - r0)):
            for j in range(min(ccol, CELLS - c0)):
                block[i * ccol + j] = cols[c0 + j][r0 + i]
        if sys.byteorder != "little":
            block.byteswap()
        stored = zlib.compress(block.tobytes(), 4)
        address = w.add(stored)
        mask = 1 if mutate == "filter_mask" and (r0, c0) == (2000, 0) else 0
        keys.append((len(stored), mask, (r0, c0, 0), address))
    if mutate == "missing_chunk":
        keys = keys[:-1]
    if mutate == "duplicate_chunk":
        keys.append(keys[0])
    btree = chunk_btree(w, keys, (FRAMES, CELLS, 0), two_level=True)
    dtype = F32LE if mutate == "f32" else H.H5T_IEEE_F64LE
    layout = struct.pack("<BBBQIII", 3, 2, 3, btree, crow, ccol, 8)
    unit = "volts" if mutate == "unit" else "n.a."
    data = object_header(w, [(H.MSG_DATASPACE, dataspace((FRAMES, CELLS))), (H.MSG_DATATYPE, pad8(dtype)),
                             (H.MSG_LAYOUT, layout),
                             (H.MSG_FILTER, deflate_pipeline(6 if mutate == "level" else 4, mutate == "shuffle")),
                             (H.MSG_ATTRIBUTE, f64attr("conversion", 1.0)), (H.MSG_ATTRIBUTE, f64attr("offset", 0.0)),
                             (H.MSG_ATTRIBUTE, f64attr("resolution", -1.0)), (H.MSG_ATTRIBUTE, vstr("unit", unit))],
                         split=3)
    rrs = group_header(w, [("data", data), ("rois", None), ("timestamps", None)],
                       [vstr("neurodata_type", "RoiResponseSeries"),
                        vstr("description", "other" if mutate == "description" else DESC)])
    deconv = group_header(w, [("Deconvolved", rrs)], [vstr("neurodata_type", "Fluorescence")])
    decoy = contiguous(w, struct.pack("<4d", 1, 2, 3, 4), (2, 2), H.H5T_IEEE_F64LE)
    dff_rrs = group_header(w, [("data", decoy)], [vstr("neurodata_type", "RoiResponseSeries")])
    dff = group_header(w, [("DfOverF", dff_rrs)], [vstr("neurodata_type", "Fluorescence")])
    # PlaneSegmentation: ROI rows interleave cells and non-cells.
    rois = CELLS + len(NONCELL)
    pni, isc, nxt = [], [], 0
    for i in range(rois):
        if i in NONCELL:
            pni.append(-1)
            isc.append(0)
        else:
            pni.append(nxt)
            isc.append(1)
            nxt += 1
    assert nxt == CELLS
    if mutate == "pni_order":
        a, b = pni.index(3), pni.index(4)
        pni[a], pni[b] = pni[b], pni[a]
    if mutate == "iscell":
        isc[0] = 1
    pni_raw = struct.pack(f"<{rois}q", *pni)
    pchunk = 32
    pkeys = []
    for start in range(0, rois, pchunk):
        part = pni_raw[start * 8 : (start + pchunk) * 8]
        part += b"\0" * (pchunk * 8 - len(part))
        stored = zlib.compress(part, 4)
        pkeys.append((len(stored), 0, (start, 0), w.add(stored)))
    pbtree = chunk_btree(w, pkeys, (rois, 0), two_level=False)
    pni_ds = object_header(w, [(H.MSG_DATASPACE, dataspace((rois,))), (H.MSG_DATATYPE, pad8(I64LE)),
                               (H.MSG_LAYOUT, struct.pack("<BBBQII", 3, 2, 2, pbtree, pchunk, 8)),
                               (H.MSG_FILTER, deflate_pipeline(4))])
    isc_ds = contiguous(w, bytes(isc), (rois,), U8)
    id_ds = contiguous(w, struct.pack(f"<{rois}q", *range(rois)), (rois,), I64LE)
    seg = group_header(w, [("id", id_ds), ("iscell", isc_ds), ("paper_neuron_index", pni_ds)],
                       [vstr("neurodata_type", "PlaneSegmentation")])
    imseg = group_header(w, [("PlaneSegmentation", seg)])
    ophys = group_header(w, [("Deconvolved", deconv), ("DfOverF", dff), ("ImageSegmentation", imseg)])
    processing = group_header(w, [("ophys", ophys)])
    root_btree, root_heap = group(w, [("identifier", ident), ("processing", processing)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf)


def memory_layout(payload: bytes) -> dict[str, object]:
    store = H.BlockStore(Path("/nonexistent"), len(payload), BLOCK)
    store.cache = {i: payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
    layout = P.read_layout(H.H5File(store, len(payload)))
    layout["used"] = sorted(store.used)
    return layout


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("blk_*.bin"):
        old.unlink()
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def write_pins(recipe: Path, payload: bytes) -> None:
    lay = memory_layout(payload)
    P.write_tsv(recipe / "sessions.tsv", P.SESSION_HEADER,
                [[1, "XX-1-1L", "20250101", AID, "sub-XX-1-1L/sub-XX-1-1L_ses-20250101_behavior+ophys.nwb",
                  "https://example.invalid/blob", len(payload), "e-1", "0" * 64, lay["identifier"], lay["frames"],
                  lay["cells"], lay["rois"], lay["chunk_btree"], lay["chunk_count"],
                  ",".join(str(i) for i in lay["selected_roi_ids"]), ",".join(str(b) for b in lay["used"])]])
    P.write_tsv(recipe / "chunks.tsv", P.CHUNK_HEADER, [[AID, r, a, s] for r, a, s in lay["col0"]])


def run_verify(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(HERE / "verify_deconv.py"), "--data-root", str(root / "data"),
                           "--recipe-dir", str(root / "recipe"), "--block-size", str(BLOCK), "--no-manifest"],
                          capture_output=True, text=True)


def main() -> int:
    P.BLOCK_SIZE = BLOCK
    P.MIN_FRAMES = 1000
    payload = make_file()
    truth = truth_columns()
    with tempfile.TemporaryDirectory(prefix="dandi002050_selftest_") as tmp:
        root = Path(tmp)
        recipe = root / "recipe"
        recipe.mkdir()
        write_pins(recipe, payload)
        lay = memory_layout(payload)
        if (lay["frames"], lay["cells"], lay["rois"], lay["chunk_count"]) != (FRAMES, CELLS, CELLS + 15, 6):
            raise SystemExit(f"selftest FAILED: layout {lay}")
        if lay["selected_roi_ids"] != [1, 2, 3, 4, 8, 9, 10, 12, 13, 14]:
            raise SystemExit(f"selftest FAILED: selected ROI ids {lay['selected_roi_ids']}")
        downloads = root / "data" / "downloads" / P.DATASET_ID
        ns = argparse.Namespace(download_dir=str(downloads), recipe_dir=str(recipe))
        meta = downloads / "sessions" / AID / "meta"
        store_blocks(payload, meta, skip={0})
        if P.cmd_meta_plan(ns) != 3:
            raise SystemExit("selftest FAILED: missing block not reported")
        store_blocks(payload, meta)
        if P.cmd_meta_plan(ns) != 0:
            raise SystemExit("selftest FAILED: meta-plan did not resolve")
        ranges = P.read_tsv(downloads / "chunk_ranges.tsv")
        if [int(r["row_offset"]) for r in ranges] != [0, 2000, 4000]:
            raise SystemExit(f"selftest FAILED: chunk ranges {ranges}")
        for r in ranges:  # exactly what download.sh range-fetches
            out = downloads / r["local_path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(payload[int(r["start"]) : int(r["end"]) + 1])
        P.cmd_inventory(ns)
        P.cmd_build(argparse.Namespace(data_root=str(root / "data"), recipe_dir=str(recipe)))
        rows = [json.loads(x) for x in (root / "data" / "index" / P.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        kept = [r["paper_neuron_index"] for r in rows]
        if kept != [0, 3, 6, 7, 8, 9]:
            raise SystemExit(f"selftest FAILED: kept columns {kept}")
        for r in rows:
            data = (root / "data" / r["sample_path"]).read_bytes()
            if data != struct.pack(f"<{FRAMES}d", *truth[r["paper_neuron_index"]]):
                raise SystemExit(f"selftest FAILED: column {r['paper_neuron_index']} decoded wrongly")
            if r["value_count"] != FRAMES or PAD_MARK in struct.unpack(f"<{FRAMES}d", data):
                raise SystemExit("selftest FAILED: edge-chunk padding leaked into a sample")
        rnd = [r for r in rows if r["paper_neuron_index"] == 6][0]
        if rnd["negative_count"] != 2 or rnd["min"] != -2.7755575615628914e-17:
            raise SystemExit(f"selftest FAILED: round-off negative accounting {rnd}")
        stats = json.loads((root / "data" / "filtered" / P.DATASET_ID / "build_stats.json").read_text())
        if stats["dropped"] != {"all_zero": 1, "under_0.1pct_nonzero": 1, "non_finite": 1, "negative": 1}:
            raise SystemExit(f"selftest FAILED: drop counts {stats['dropped']}")
        good = run_verify(root)
        if good.returncode != 0:
            raise SystemExit(f"selftest FAILED: verifier rejected a good build: {good.stdout}{good.stderr}")
        print("selftest " + good.stdout.strip())
        victim = root / "data" / rows[0]["sample_path"]
        blob = bytearray(victim.read_bytes())
        blob[8 * 5] ^= 0x01
        victim.write_bytes(bytes(blob))
        if run_verify(root).returncode == 0:
            raise SystemExit("selftest FAILED: verifier accepted a tampered sample")
        print("selftest tamper_reject_ok")
        first = downloads / ranges[0]["local_path"]
        first.write_bytes(first.read_bytes()[:-5])
        try:
            P.cmd_inventory(ns)
        except (ValueError, SystemExit) as exc:
            print(f"selftest truncated_chunk_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: truncated chunk accepted")
        print(f"selftest decode_ok samples={len(rows)} dropped={stats['dropped']}")
    for case in ("f32", "chunk_shape", "level", "shuffle", "unit", "description", "missing_chunk",
                 "duplicate_chunk", "filter_mask", "pni_order", "iscell"):
        try:
            memory_layout(make_file(case))
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:80]!r}")
            continue
        raise SystemExit(f"selftest FAILED: corrupted case {case!r} was accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
