#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the DANDI:001337 decode, build and verify path.

Writes small NWB-like HDF5 files byte by byte: superblock v0, v1 object headers
(one with a continuation block), symbol-table groups (two-level root B-tree,
a soft link), variable-length scalar string datasets (/identifier, imaging
plane location/indicator, subject id/genotype), a /general/devices/OSU_2P_1
group and a core TwoPhotonSeries /acquisition/<name>.tif whose data is a
[12, 64, 64] H5T_STD_U8LE array in deflate(4) chunks of [5, 16, 16] (3 chunk
rows, the last an HDF5 edge chunk padded with a marker value) plus a scalar
starting_time with the pinned rate. The self-test shrinks the geometry
(512 -> 64 px, 32 -> 16 px tiles, 161 -> 5 frames per chunk row; the code is
geometry-generic) and the block size to 4 KiB. The chunk B-tree has one
internal level over leaves of 6 entries, so the 16 time-row-0 chunks span
three leaves and the pruned walk must stop inside the third. Time-row-0
chunks are interleaved in the file with row-1/2 chunks and a large gap, so
span coalescing produces more than one span.

Every tile holds distinct per-pixel values, so a transposed, shifted or
mis-ordered reassembly cannot match the truth array. The test runs the real
meta-plan (MissingBlock reporting), inventory, build and the independent
verify_counts.py against a temporary DATA_DIR on two files (one kept, one
dropped as under 1% nonzero), checks that a tampered sample, a truncated span
and an all-zero file are rejected, and that corrupted file variants fail the
structural walk.
"""

from __future__ import annotations

import argparse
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
import zf2p as M  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
U16LE = bytes.fromhex("10000000020000000000100000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
BLOCK = 4096
T_CHUNK = 5
FRAMES = 2 * T_CHUNK + 2
SIDE, TILE = 64, 16
AIDS = ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"]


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
        filters.insert(0, struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", 1, 0))
    return struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)


def scalar_dataset(w: Writer, raw: bytes, dtype: bytes, attrs: list[bytes] = ()) -> int:
    msgs = [(H.MSG_DATASPACE, struct.pack("<BBBB4x", 1, 0, 0, 0)), (H.MSG_DATATYPE, pad8(dtype)),
            (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(raw), len(raw)))]
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs)


def chunk_btree(w: Writer, keys: list[tuple[int, int, tuple[int, ...], int]], end: tuple[int, ...],
                fanout: int) -> int:
    """keys sorted by offsets: (stored, mask, offsets incl. trailing 0, address); one internal level."""
    rank1 = len(end)

    def key(stored: int, mask: int, offsets: tuple[int, ...]) -> bytes:
        return struct.pack("<II" + "Q" * rank1, stored, mask, *offsets)

    def node(level: int, entries: list[tuple[bytes, int]], last: bytes) -> int:
        body = b"TREE" + bytes([1, level]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
        for k, child in entries:
            body += k + struct.pack("<Q", child)
        return w.add(body + last)

    end_key = key(0, 0, end)
    groups = [keys[i : i + fanout] for i in range(0, len(keys), fanout)]
    leaves = []
    for n, part in enumerate(groups):
        last = key(0, 0, groups[n + 1][0][2]) if n + 1 < len(groups) else end_key
        leaves.append((key(*part[0][:3]), node(0, [(key(s, m, o), a) for s, m, o, a in part], last)))
    return node(1, leaves, end_key)


def truth_frames(seed: int, sparse: bool = False, zero: bool = False) -> bytes:
    """[FRAMES, SIDE, SIDE] uint8 sparse counts with a unique value pattern per pixel position."""
    rng = random.Random(seed)
    out = bytearray(FRAMES * SIDE * SIDE)
    if zero:
        return bytes(out)
    for t in range(FRAMES):
        for y in range(SIDE):
            for x in range(SIDE):
                if sparse:
                    v = 3 if (t, y, x) == (1, 7, 9) else 0
                elif rng.random() < 0.3:
                    # depends on t, y and x so that any axis mix-up changes the bytes
                    v = 1 + (t * 7 + y * 3 + x * 5 + rng.randint(0, 2)) % 23
                else:
                    v = 0
                out[(t * SIDE + y) * SIDE + x] = v
    return bytes(out)


def make_file(seed: int, sparse: bool = False, zero: bool = False, mutate: str = "") -> tuple[bytes, bytes]:
    w = Writer()
    ident = f"ident-{seed}"
    series = f"syn_{seed}_Z_{seed}_0.tif"
    names = ["TwoPhotonSeries", "core", M.TPS_DESCRIPTION, "other", M.UNIT, "volts", ident, "seconds",
             M.LOCATION, "Cortex", "H2B:GCaMP6s", f"subject-{seed}", "nac -/-; Elavl3-H2B:GCaMP6s"]
    heap = GlobalHeap(w, names)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    fattr = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    sds = lambda text: scalar_dataset(w, heap.ref(text), VLEN_STR)  # noqa: E731
    ident_ds = sds(ident)
    frames = truth_frames(seed, sparse, zero)
    tc = T_CHUNK
    grid = [(t, y, x) for t in range(0, FRAMES, tc) for y in range(0, SIDE, TILE) for x in range(0, SIDE, TILE)]
    payloads = {}
    for t0, y0, x0 in grid:
        tile = bytearray(tc * TILE * TILE)
        for t in range(tc):
            for i in range(TILE):
                for j in range(TILE):
                    if t0 + t < FRAMES:
                        tile[(t * TILE + i) * TILE + j] = frames[((t0 + t) * SIDE + y0 + i) * SIDE + x0 + j]
                    else:
                        tile[(t * TILE + i) * TILE + j] = 77  # edge-chunk padding (never in row 0)
        payloads[(t0, y0, x0)] = zlib.compress(bytes(tile), 4)
    # File order: row-1/2 chunks interleaved with row-0 chunks, plus a big gap
    # after the first 8 row-0 chunks so that coalescing yields several spans.
    order = sorted(grid, key=lambda k: (k[1], k[2], k[0]))
    addresses = {}
    row0_seen = 0
    for k in order:
        addresses[k] = w.add(payloads[k])
        if k[0] == 0:
            row0_seen += 1
            if row0_seen == 8:
                w.add(b"\x55" * 9000)
    keys = []
    for k in sorted(grid):
        mask = 1 if mutate == "filter_mask" and k == (0, 16, 16) else 0
        keys.append((len(payloads[k]), mask, (*k, 0), addresses[k]))
    if mutate == "missing_chunk":
        keys = [entry for entry in keys if entry[2] != (0, 48, 48, 0)]
    btree = chunk_btree(w, keys, (FRAMES, SIDE, SIDE, 0), fanout=6)
    dtype = U16LE if mutate == "u16" else M.H5T_STD_U8LE
    layout = struct.pack("<BBBQIIII", 3, 2, 4, btree, tc, TILE, 8 if mutate == "chunk_shape" else TILE, 1)
    shape = (FRAMES + 1 if mutate == "shape" else FRAMES, SIDE, SIDE)
    data = object_header(w, [(H.MSG_DATASPACE, dataspace(shape)), (H.MSG_DATATYPE, pad8(dtype)),
                             (H.MSG_LAYOUT, layout),
                             (H.MSG_FILTER, deflate_pipeline(6 if mutate == "level" else 4, mutate == "shuffle")),
                             (H.MSG_ATTRIBUTE, fattr("conversion", 1.0)), (H.MSG_ATTRIBUTE, fattr("offset", 0.0)),
                             (H.MSG_ATTRIBUTE, fattr("resolution", -1.0)),
                             (H.MSG_ATTRIBUTE, vstr("unit", "volts" if mutate == "unit" else M.UNIT))],
                         split=3)
    starting = scalar_dataset(w, struct.pack("<d", 0.0), H.H5T_IEEE_F64LE,
                              [fattr("rate", 2.5 if mutate == "rate" else M.RATE_HZ), vstr("unit", "seconds")])
    device = group_header(w, [("dummy", ident_ds)], [vstr("neurodata_type", "core")])
    plane = group_header(w, [("location", sds("Cortex" if mutate == "location" else M.LOCATION)),
                             ("indicator", sds("H2B:GCaMP6s")), ("device", None)],
                         [vstr("neurodata_type", "core")])
    tps = group_header(w, [("data", data), ("starting_time", starting), ("imaging_plane", plane)],
                       [vstr("neurodata_type", "TwoPhotonSeries"), vstr("namespace", "core"),
                        vstr("description", "other" if mutate == "description" else M.TPS_DESCRIPTION)])
    acq_entries = [(series, tps)]
    if mutate == "two_series":
        acq_entries.append(("extra.tif", tps))
    acquisition = group_header(w, acq_entries)
    devices = group_header(w, [("OtherScope" if mutate == "device" else M.DEVICE, device)])
    ophys = group_header(w, [("ImagingPlane", plane)])
    subject = group_header(w, [("subject_id", sds(f"subject-{seed}")),
                               ("genotype", sds("nac -/-; Elavl3-H2B:GCaMP6s"))])
    general = group_header(w, [("devices", devices), ("optophysiology", ophys), ("subject", subject)])
    root_btree, root_heap = group(w, [("identifier", ident_ds), ("acquisition", acquisition),
                                      ("general", general)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), frames[: T_CHUNK * SIDE * SIDE]


def memory_layout(payload: bytes) -> dict[str, object]:
    store = H.BlockStore(Path("/nonexistent"), len(payload), BLOCK)
    store.cache = {i: payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
    layout = M.read_layout(H.H5File(store, len(payload)))
    layout["used"] = sorted(store.used)
    return layout


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("blk_*.bin"):
        old.unlink()
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def write_pins(recipe: Path, files: list[bytes]) -> None:
    rows, chunks = [], []
    for n, (aid, payload) in enumerate(zip(AIDS, files)):
        lay = memory_layout(payload)
        rows.append([n + 1, f"000000-Fish{n}", n + 3, aid, f"sub-syn-{n}/x.nwb", "https://example.invalid/blob",
                     len(payload), "e-1", "0" * 64, lay["series_name"], lay["identifier"], lay["subject_id"],
                     lay["genotype"], lay["indicator"], lay["frames"], lay["chunk_btree"],
                     ",".join(str(b) for b in lay["used"])])
        chunks += [[aid, t0, y0, x0, a, s] for t0, y0, x0, a, s in lay["prefix"]]
    M.write_tsv(recipe / "files.tsv", M.FILE_HEADER, rows)
    M.write_tsv(recipe / "chunks.tsv", M.CHUNK_HEADER, chunks)


def fetch_spans(downloads: Path, files: dict[str, bytes]) -> list[dict[str, str]]:
    ranges = M.read_tsv(downloads / "span_ranges.tsv")
    for r in ranges:  # exactly what download.sh range-fetches
        out = downloads / r["local_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(files[r["asset_id"]][int(r["start"]) : int(r["end"]) + 1])
    return ranges


def run_verify(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(HERE / "verify_counts.py"), "--data-root", str(root / "data"),
                           "--recipe-dir", str(root / "recipe"), "--geometry", f"{T_CHUNK},{SIDE},{TILE}",
                           "--min-samples", "1", "--no-manifest"], capture_output=True, text=True)


def fixture(root: Path, payloads: list[bytes]) -> tuple[Path, argparse.Namespace, dict[str, bytes]]:
    recipe = root / "recipe"
    recipe.mkdir()
    write_pins(recipe, payloads)
    downloads = root / "data" / "downloads" / M.DATASET_ID
    files = dict(zip(AIDS, payloads))
    return downloads, argparse.Namespace(download_dir=str(downloads), recipe_dir=str(recipe)), files


def main() -> int:
    M.BLOCK_SIZE = BLOCK
    M.FRAMES = FRAMES
    M.CHUNK_T = M.PREFIX_FRAMES = T_CHUNK
    M.SIDE, M.TILE = SIDE, TILE
    M.SPAN_GAP = 4096
    good, truth = make_file(1)
    sparse, _ = make_file(2, sparse=True)
    with tempfile.TemporaryDirectory(prefix="dandi001337_selftest_") as tmp:
        root = Path(tmp)
        downloads, ns, files = fixture(root, [good, sparse])
        lay = memory_layout(good)
        if (lay["frames"], len(lay["prefix"]), lay["indicator"]) != (FRAMES, (SIDE // TILE) ** 2, "H2B:GCaMP6s"):
            raise SystemExit(f"selftest FAILED: layout {lay['frames']} {len(lay['prefix'])} {lay['indicator']}")
        for aid, payload in files.items():
            store_blocks(payload, downloads / "files" / aid / "meta", skip={0} if aid == AIDS[0] else set())
        if M.cmd_meta_plan(ns) != 3:
            raise SystemExit("selftest FAILED: missing block not reported")
        for aid, payload in files.items():
            store_blocks(payload, downloads / "files" / aid / "meta")
        if M.cmd_meta_plan(ns) != 0:
            raise SystemExit("selftest FAILED: meta-plan did not resolve")
        ranges = fetch_spans(downloads, files)
        per_asset = [sum(1 for r in ranges if r["asset_id"] == aid) for aid in AIDS]
        if min(per_asset) < 2:
            raise SystemExit(f"selftest FAILED: expected >= 2 spans per file, got {per_asset}")
        M.cmd_inventory(ns)
        M.cmd_build(argparse.Namespace(data_root=str(root / "data"), recipe_dir=ns.recipe_dir))
        rows = [json.loads(x) for x in (root / "data" / "index" / M.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        if [r["asset_id"] for r in rows] != [AIDS[0]]:
            raise SystemExit(f"selftest FAILED: kept {[r['asset_id'] for r in rows]}")
        if (root / "data" / rows[0]["sample_path"]).read_bytes() != truth:
            raise SystemExit("selftest FAILED: frames reassembled wrongly")
        stats = json.loads((root / "data" / "filtered" / M.DATASET_ID / "build_stats.json").read_text())
        if [d["reason"] for d in stats["dropped"]] != ["under_1pct_nonzero"]:
            raise SystemExit(f"selftest FAILED: drops {stats['dropped']}")
        result = run_verify(root)
        if result.returncode != 0:
            raise SystemExit(f"selftest FAILED: verifier rejected a good build: {result.stdout}{result.stderr}")
        print("selftest reassembly_ok " + result.stdout.strip())
        victim = root / "data" / rows[0]["sample_path"]
        blob = bytearray(victim.read_bytes())
        blob[3 * SIDE * SIDE + 40 * SIDE + 40] ^= 0x01
        victim.write_bytes(bytes(blob))
        if run_verify(root).returncode == 0:
            raise SystemExit("selftest FAILED: verifier accepted a tampered sample")
        print("selftest tamper_reject_ok")
        first = downloads / ranges[0]["local_path"]
        first.write_bytes(first.read_bytes()[:-5])
        try:
            M.cmd_inventory(ns)
        except (ValueError, SystemExit) as exc:
            print(f"selftest truncated_span_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: truncated span accepted")
    # An all-zero file passes the structural walk but must fail inventory.
    with tempfile.TemporaryDirectory(prefix="dandi001337_selftest_") as tmp:
        zero, _ = make_file(3, zero=True)
        downloads, ns, files = fixture(Path(tmp), [zero, sparse])
        for aid, payload in files.items():
            store_blocks(payload, downloads / "files" / aid / "meta")
        M.cmd_meta_plan(ns)
        fetch_spans(downloads, files)
        try:
            M.cmd_inventory(ns)
        except SystemExit as exc:
            print(f"selftest all_zero_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: all-zero file accepted")
    for case in ("u16", "chunk_shape", "level", "shuffle", "unit", "description", "missing_chunk",
                 "filter_mask", "rate", "location", "device", "shape", "two_series"):
        try:
            memory_layout(make_file(1, mutate=case)[0])
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:80]!r}")
            continue
        raise SystemExit(f"selftest FAILED: corrupted case {case!r} was accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
