#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the DANDI:001461 decode, build and verify path.

Writes a tiny AIND-NWB-like HDF5 file byte by byte (superblock v0, v1 object
headers incl. one continuation block, symbol-table groups with a two-level
root B-tree, a variable-length scalar /identifier, and
/processing/{VISp_0,VISl_3}/event_timeseries/{data,rois,timestamps} plus a
decoy dff_timeseries and a non-plane `running` module), with contiguous
H5T_IEEE_F32LE [frames x ROIs] event matrices of known content. It then runs
the real meta-plan (MissingBlock reporting, 4 KiB blocks), inventory, build
and the independent verify_events.py against a temporary DATA_DIR, checks the
drop rule on purpose-built columns (all-zero, 2 nonzero of 2500, 3 nonzero,
NaN, negative value) and checks that corrupted variants are rejected.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nwb_hdf5 as H  # noqa: E402
import texture_events as T  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I64LE = bytes.fromhex("10080000080000000000400000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
BLOCK = 4096
FRAMES = 2500
IDENT = "11111111-2222-4333-8444-555555555555"
AID = "00000000-0000-0000-0000-000000000001"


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
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def dataset(w: Writer, raw: bytes, shape: tuple[int, ...], dtype: bytes, attrs: list[bytes],
            split: int | None = None, layout_class: int = 1, filtered: bool = False) -> int:
    address = w.add(raw)
    dataspace = struct.pack("<BBBB4x", 1, len(shape), 0, 0) + struct.pack("<" + "Q" * len(shape), *shape)
    if layout_class == 2:
        layout = struct.pack("<BBBQ", 3, 2, len(shape) + 1, UNDEF) + struct.pack("<" + "I" * (len(shape) + 1), *shape, 4)
    else:
        layout = struct.pack("<BBQQ", 3, 1, address, len(raw))
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout)]
    if filtered:
        deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
        msgs.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=split)


def matrices() -> dict[str, list[list[float]]]:
    """Column-major truth: plane -> list of ROI columns."""
    rng = random.Random(1461)

    def sparse(rate: float) -> list[float]:
        return [struct.unpack("<f", struct.pack("<f", rng.expovariate(4.0)))[0] if rng.random() < rate else 0.0
                for _ in range(FRAMES)]

    p0 = [sparse(0.05), [0.0] * FRAMES, [0.0] * FRAMES, [0.0] * FRAMES, sparse(0.03)]
    p0[2][100], p0[2][2000] = 0.25, 0.75  # 2 nonzero of 2500 -> 2000 < 2500 -> dropped
    p0[3][7], p0[3][900], p0[3][2499] = 0.5, 1.5, 2.0  # 3 nonzero -> 3000 >= 2500 -> kept
    p0[4][50] = float("nan")     # non-finite -> dropped
    p1 = [sparse(0.08), sparse(0.02), sparse(0.10)]
    p1[1][10] = -0.125           # genuine negative value -> kept, counted
    return {"VISp_0": p0, "VISl_3": p1}


def make_file(mutate: str = "") -> bytes:
    w = Writer()
    names = ["RoiResponseSeries", "a.u.", "NWBFile", "ProcessingModule", "seconds", IDENT, "volts", "other-id",
             "DfOverF"]
    heap = GlobalHeap(w, names)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f32attr = lambda name, value: attribute(name, H.H5T_IEEE_F32LE, struct.pack("<f", value))  # noqa: E731
    ident = dataset(w, heap.ref("other-id" if mutate == "identifier" else IDENT), (), VLEN_STR, [])
    # dataspace for a scalar: rank 0 (dataset() emits version-1 rank-0)
    plane_headers = []
    for pname, cols in matrices().items():
        rois = len(cols)
        frames = FRAMES - 1 if (mutate == "frame_mismatch" and pname == "VISl_3") else FRAMES
        flat = array.array("f", [cols[j][t] for t in range(frames) for j in range(rois)])
        if sys.byteorder != "little":
            flat.byteswap()
        dtype = H.H5T_IEEE_F64LE if (mutate == "f64" and pname == "VISp_0") else H.H5T_IEEE_F32LE
        raw = flat.tobytes() if dtype == H.H5T_IEEE_F32LE else struct.pack(f"<{frames * rois}d", *array.array("f", flat))
        unit = "volts" if (mutate == "unit" and pname == "VISl_3") else "a.u."
        data = dataset(w, raw, (frames, rois), dtype,
                       [f32attr("conversion", 1.0), f32attr("offset", 0.0), f32attr("resolution", -1.0),
                        vstr("unit", unit)],
                       split=2 if pname == "VISp_0" else None,
                       layout_class=2 if (mutate == "chunked" and pname == "VISl_3") else 1,
                       filtered=mutate == "filtered" and pname == "VISp_0")
        nroi = rois + 1 if (mutate == "rois_shape" and pname == "VISp_0") else rois
        rois_ds = dataset(w, struct.pack(f"<{nroi}q", *range(nroi)), (nroi,), I64LE, [])
        ts = dataset(w, struct.pack(f"<{frames}d", *[i / 10.0 for i in range(frames)]), (frames,),
                     H.H5T_IEEE_F64LE, [vstr("unit", "seconds")])
        ntype = "DfOverF" if (mutate == "neurodata_type" and pname == "VISp_0") else "RoiResponseSeries"
        ets = group_header(w, [("data", data), ("rois", rois_ds), ("timestamps", ts)], [vstr("neurodata_type", ntype)])
        decoy_data = dataset(w, raw[: 4 * rois * 10], (10, rois), H.H5T_IEEE_F32LE, [])
        dff = group_header(w, [("data", decoy_data)], [vstr("neurodata_type", "RoiResponseSeries")])
        entries = [("dff_timeseries", dff)]
        if not (mutate == "no_events" and pname == "VISl_3"):
            entries.append(("event_timeseries", ets))
        plane_headers.append((pname, group_header(w, entries, [vstr("neurodata_type", "ProcessingModule")])))
    running_ts = dataset(w, struct.pack("<4d", 1, 2, 3, 4), (4,), H.H5T_IEEE_F64LE, [])
    running = group_header(w, [("timestamps", running_ts)])
    processing = group_header(w, plane_headers + [("running", running)])
    root_btree, root_heap = group(w, [("identifier", ident), ("processing", processing)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                             (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    eof = len(w.buf) + (8 if mutate == "bad_eof" else 0)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf)


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("blk_*.bin"):
        old.unlink()
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def write_pins(recipe: Path, payload: bytes) -> None:
    store = H.BlockStore(Path("/nonexistent"), len(payload), BLOCK)
    store.cache = {i: payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
    layout = T.read_layout(H.H5File(store, len(payload)))
    pl = layout["planes"]
    T.write_tsv(recipe / "sessions.tsv",
                ["order", "subject_id", "asset_id", "path", "blob_url", "size_bytes", "dandi_etag", "dandi_sha256",
                 "nwb_identifier", "frames", "planes", "rois", "event_bytes", "meta_blocks"],
                [[1, "700001", AID, "sub-700001/x_ophys.nwb", "https://example.invalid/blob", len(payload), "e-1", "0" * 64,
                  layout["identifier"], FRAMES, len(pl), sum(p["rois"] for p in pl.values()),
                  sum(p["nbytes"] for p in pl.values()), ",".join(str(b) for b in sorted(store.used))]])
    T.write_tsv(recipe / "planes.tsv", ["asset_id", "plane", "frames", "rois", "data_address", "data_bytes"],
                [[AID, n, p["frames"], p["rois"], p["address"], p["nbytes"]] for n, p in sorted(pl.items())])


def run_pipeline(root: Path, payload: bytes) -> None:
    recipe = root / "recipe"
    downloads = root / "data" / "downloads" / T.DATASET_ID
    ns = argparse.Namespace(download_dir=str(downloads), recipe_dir=str(recipe))
    store_blocks(payload, downloads / "sessions" / AID / "meta", skip={0})
    if T.cmd_meta_plan(ns) != 3:
        raise SystemExit("selftest FAILED: missing block not reported")
    store_blocks(payload, downloads / "sessions" / AID / "meta")
    if T.cmd_meta_plan(ns) != 0:
        raise SystemExit("selftest FAILED: meta-plan did not resolve")
    for r in T.read_tsv(downloads / "data_ranges.tsv"):  # exactly what download.sh range-fetches
        out = downloads / r["local_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(payload[int(r["start"]) : int(r["end"]) + 1])
    T.cmd_inventory(ns)
    T.cmd_build(argparse.Namespace(data_root=str(root / "data"), recipe_dir=str(recipe)))


def main() -> int:
    T.BLOCK_SIZE = BLOCK
    payload = make_file()
    truth = matrices()
    with tempfile.TemporaryDirectory(prefix="dandi001461_selftest_") as tmp:
        root = Path(tmp)
        (root / "recipe").mkdir()
        write_pins(root / "recipe", payload)
        run_pipeline(root, payload)
        rows = [json.loads(x) for x in (root / "data" / "index" / T.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        kept = sorted((r["plane"], r["roi_column"]) for r in rows)
        want = sorted([("VISp_0", 0), ("VISp_0", 3), ("VISl_3", 0), ("VISl_3", 1), ("VISl_3", 2)])
        if kept != want:
            raise SystemExit(f"selftest FAILED: kept {kept} != {want}")
        for r in rows:
            data = (root / "data" / r["sample_path"]).read_bytes()
            expect = array.array("f", truth[r["plane"]][r["roi_column"]])
            if sys.byteorder != "little":
                expect.byteswap()
            if data != expect.tobytes():
                raise SystemExit(f"selftest FAILED: column {r['plane']}:{r['roi_column']} decoded wrongly")
        neg = [r for r in rows if r["plane"] == "VISl_3" and r["roi_column"] == 1][0]
        if neg["negative_count"] != 1 or neg["min"] != -0.125:
            raise SystemExit(f"selftest FAILED: negative accounting {neg}")
        stats = json.loads((root / "data" / "filtered" / T.DATASET_ID / "build_stats.json").read_text())
        if stats["dropped"] != {"all_zero": 1, "under_0.1pct_nonzero": 1, "non_finite": 1}:
            raise SystemExit(f"selftest FAILED: drop counts {stats['dropped']}")
        subprocess.run([sys.executable, str(HERE / "verify_events.py"), "--data-root", str(root / "data"),
                        "--recipe-dir", str(root / "recipe"), "--block-size", str(BLOCK), "--no-manifest"], check=True)
        # Tamper with one sample: the independent verifier must reject it.
        victim = root / "data" / rows[0]["sample_path"]
        blob = bytearray(victim.read_bytes())
        blob[0] ^= 0x01
        victim.write_bytes(bytes(blob))
        bad = subprocess.run([sys.executable, str(HERE / "verify_events.py"), "--data-root", str(root / "data"),
                              "--recipe-dir", str(root / "recipe"), "--block-size", str(BLOCK), "--no-manifest"],
                             capture_output=True, text=True)
        if bad.returncode == 0:
            raise SystemExit("selftest FAILED: verifier accepted a tampered sample")
        print("selftest tamper_reject_ok")
        print(f"selftest decode_ok samples={len(rows)} dropped={stats['dropped']}")
        # Corrupted variants must be rejected by the structural walk or the pins.
        for case in ("chunked", "filtered", "f64", "unit", "rois_shape", "neurodata_type", "no_events",
                     "frame_mismatch", "identifier", "bad_eof"):
            bad_payload = make_file(case)
            try:
                if case == "identifier":
                    store = H.BlockStore(Path("/nonexistent"), len(bad_payload), BLOCK)
                    store.cache = {i: bad_payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
                    layout = T.read_layout(H.H5File(store, len(bad_payload)))
                    sessions, planes = T.load_pins(root / "recipe")
                    T.check_layout_against_pins(sessions[0], planes[AID], layout)
                else:
                    store = H.BlockStore(Path("/nonexistent"), len(bad_payload), BLOCK)
                    store.cache = {i: bad_payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
                    T.read_layout(H.H5File(store, len(bad_payload)))
            except (ValueError, KeyError) as exc:
                print(f"selftest reject_ok case={case} reason={str(exc)[:80]!r}")
                continue
            raise SystemExit(f"selftest FAILED: corrupted case {case!r} was accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
