#!/usr/bin/env python3
"""Independent verification for hf_pilarnet_m_lartpc_point_records_f32.

Re-walks the HDF5 structures with its own minimal code (it does not import
the build reader), re-extracts every chunk-0 event of the `point` dataset,
and checks the samples, the index and the manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_pilarnet_m_lartpc_point_records_f32"
# series_id -> (source columns, expected values, expected bytes); columns 0-2 (voxel indices,
# widened integer code) and 3 (voxel value) are not emitted, but 0-2 are still validated below
SERIES = {
    "deposited_energy_de_mev_f32": ((4,), 9_424_869, 37_699_476),
    "absolute_time_ns_f32": ((5,), 9_424_869, 37_699_476),
    "ionization_electrons_f32": ((6,), 9_424_869, 37_699_476),
    "step_length_dx_mm_f32": ((7,), 9_424_869, 37_699_476),
}
RECIPE_VALUES = 37_699_476
RECIPE_BYTES = 150_797_904
PREFIX = ("generic_v2_66800_v2.h5.bytes_0-341408298", 0, 341_408_299)
TAIL = ("generic_v2_66800_v2.h5.bytes_9309950283-9309962570", 9_309_950_283, 12_288)
EXPECTED_SAMPLES = 2_088
EXPECTED_VALUES = 75_398_952
POINT_RANGE = (135, 14_857)


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


class Blob:
    def __init__(self, ddir: Path):
        self.parts = []
        for name, start, size in (PREFIX, TAIL):
            p = ddir / name
            if not p.is_file() or p.stat().st_size != size:
                fail(f"{p} missing or wrong size")
            self.parts.append((start, size, open(p, "rb")))

    def at(self, off: int, n: int) -> bytes:
        for start, size, fh in self.parts:
            if start <= off and off + n <= start + size:
                fh.seek(off - start)
                return fh.read(n)
        fail(f"offset {off}+{n} outside local ranges")


def locate_refs(b: Blob):
    sb = b.at(0, 48)
    if sb[:8] != b"\x89HDF\r\n\x1a\n" or sb[8] != 3:
        fail("superblock")
    root = struct.unpack_from("<Q", sb, 36)[0]
    hdr = b.at(root, 512)
    if hdr[:4] != b"OHDR":
        fail("root header")
    pos = hdr.find(b"\x05point")  # link message: name length 5 then name, then address
    if pos < 0:
        fail("no 'point' link in root header")
    point = struct.unpack_from("<Q", hdr, pos + 6)[0]
    oh = b.at(point, 16)
    nmsg, hsize = struct.unpack_from("<H", oh, 2)[0], struct.unpack_from("<I", oh, 8)[0]
    body = b.at(point + 16, hsize)
    p, btree, saw_vlen, ndims = 0, None, False, None
    for _ in range(nmsg):
        mtype, msize = struct.unpack_from("<HH", body, p)
        data = body[p + 8:p + 8 + msize]
        p += 8 + msize
        if mtype == 0x0B:
            fail("filter pipeline present")
        if mtype == 0x01:
            ndims = struct.unpack_from("<Q", data, 8)[0]
        if mtype == 0x03:
            saw_vlen = (data[0] & 15) == 9 and (data[8] & 15) == 1 and struct.unpack_from("<I", data, 12)[0] == 4
        if mtype == 0x08:
            if data[0] != 3 or data[1] != 2:
                fail("layout is not v3 chunked")
            btree = struct.unpack_from("<Q", data, 3)[0]
            cdim = struct.unpack_from("<II", data, 11)
            if cdim != (2088, 16):
                fail(f"chunk dims {cdim}")
    if not saw_vlen or btree is None or ndims != 66_800:
        fail("point dataset is not a 66,800-element vlen float32 chunked dataset")
    node = b.at(btree, 24 + 40)
    if node[:4] != b"TREE" or node[4] != 1 or node[5] != 0:
        fail("chunk B-tree root is not a level-0 raw-data node")
    csize, fmask, off0, off1 = struct.unpack_from("<IIQQ", node, 24)
    chunk = struct.unpack_from("<Q", node, 24 + 24)[0]
    if (csize, fmask, off0, off1) != (33_408, 0, 0, 0):
        fail("first B-tree key is not chunk 0")
    raw = b.at(chunk, csize)
    return [struct.unpack_from("<IQI", raw, i) for i in range(0, csize, 16)]


def heap_object(b: Blob, addr: int, idx: int) -> bytes:
    head = b.at(addr, 16)
    if head[:4] != b"GCOL":
        fail(f"GCOL signature at {addr}")
    end = addr + struct.unpack_from("<Q", head, 8)[0]
    p = addr + 16
    while p + 16 <= end:
        oidx, _, _, size = struct.unpack("<HHIQ", b.at(p, 16))
        if oidx == 0:
            break
        if oidx == idx:
            return b.at(p + 16, size)
        p += 16 + size + (-size % 8)
    fail(f"object {idx} not found in GCOL {addr}")


def expected_bytes(src: bytes, cols) -> bytes:
    """Rebuild a series sample by plain byte slicing of the 32-byte point records."""
    return b"".join(src[k + 4 * c:k + 4 * c + 4] for k in range(0, len(src), 32) for c in cols)


def check_policy(i: int, sid: str, vals: list) -> None:
    if not all(math.isfinite(v) for v in vals):
        fail(f"event {i} {sid}: non-finite value")
    if min(vals) == max(vals):
        fail(f"event {i} {sid}: constant sample")
    if sid == "ionization_electrons_f32":
        if any(v < 0 or v != math.floor(v) for v in vals):
            fail(f"event {i}: electrons not non-negative integers")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.repo_root) / a.data_dir
    b = Blob(root / "downloads" / DATASET_ID)
    refs = locate_refs(b)
    if len(refs) != EXPECTED_SAMPLES:
        fail(f"{len(refs)} refs")

    rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    if len(rows) != EXPECTED_SAMPLES * len(SERIES):
        fail(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES * len(SERIES)}")
    by_key = {}
    for r in rows:
        key = (r.get("series_id"), r.get("event_index"))
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    sample_root = root / "samples" / DATASET_ID
    if sorted(p.name for p in sample_root.iterdir()) != sorted(SERIES):
        fail(f"sample root holds {sorted(p.name for p in sample_root.iterdir())}")
    for sid in SERIES:
        want = sorted(f"samples/{DATASET_ID}/{sid}/event_{i:06d}.bin" for i in range(EXPECTED_SAMPLES))
        have_idx = sorted(r["sample_path"] for r in rows if r["series_id"] == sid)
        have_disk = sorted(f"samples/{DATASET_ID}/{sid}/{p.name}" for p in (sample_root / sid).iterdir())
        if want != have_idx or want != have_disk:
            fail(f"series {sid}: directory and index do not match the expected event files")

    seen = {sid: set() for sid in SERIES}
    tot = {sid: [0, 0, 0] for sid in SERIES}  # samples, values, bytes
    pts = []
    for i, ref in enumerate(refs):
        length, gaddr, gidx = ref
        src = heap_object(b, gaddr, gidx)
        if length == 0 or length % 8 or len(src) != 4 * length:
            fail(f"event {i}: length {length} vs object {len(src)} bytes")
        npts = length // 8
        pts.append(npts)
        allv = [v[0] for v in struct.iter_unpack("<f", src)]
        if not all(math.isfinite(v) for v in allv):
            fail(f"event {i}: non-finite value in source record")
        for c in range(3):  # source-side structural check on the (not emitted) voxel index columns
            col = allv[c::8]
            if min(col) < 0 or max(col) > 767 or any(v != math.floor(v) for v in col):
                fail(f"event {i}: source column {c} is not an integer voxel index in 0..767")
        for sid, (cols, _, _) in SERIES.items():
            row = by_key.get((sid, i))
            if row is None:
                fail(f"no index row for {sid} event {i}")
            data = (root / row["sample_path"]).read_bytes()
            if data != expected_bytes(src, cols):
                fail(f"event {i} {sid}: sample bytes differ from the strided source heap object")
            vals = [v[0] for v in struct.iter_unpack("<f", data)]
            if len(vals) != npts * len(cols):
                fail(f"event {i} {sid}: {len(vals)} values for {npts} points")
            check_policy(i, sid, vals)
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen[sid]:
                fail(f"event {i} {sid}: duplicate sample")
            seen[sid].add(digest)
            expect = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 32,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(data), "value_count": len(vals), "event_index": i,
                "point_count": npts, "min": min(vals), "max": max(vals), "sha256": digest,
            }
            for k, v in expect.items():
                if row.get(k) != v:
                    fail(f"event {i} {sid}: index {k}={row.get(k)!r}, recomputed {v!r}")
            t = tot[sid]
            t[0] += 1
            t[1] += len(vals)
            t[2] += len(data)

    if (min(pts), max(pts)) != POINT_RANGE:
        fail(f"point range {(min(pts), max(pts))}")
    if sum(pts) * 8 != EXPECTED_VALUES:
        fail(f"source values {sum(pts) * 8}")
    man = tomllib.loads(Path(a.manifest).read_text())
    man_series = {s["id"]: s for s in man["series"]}
    if sorted(man_series) != sorted(SERIES):
        fail(f"manifest series {sorted(man_series)}")
    for sid, (cols, exp_values, exp_bytes) in SERIES.items():
        n, v, nb = tot[sid]
        if (n, v, nb) != (EXPECTED_SAMPLES, exp_values, exp_bytes):
            fail(f"series {sid}: realized {n}/{v}/{nb}, expected {EXPECTED_SAMPLES}/{exp_values}/{exp_bytes}")
        ms = man_series[sid]
        if ms.get("sample_count") != n or ms.get("total_size_bytes") != nb:
            fail(f"manifest {sid}: {ms.get('sample_count')}/{ms.get('total_size_bytes')} vs {n}/{nb}")
        if ms.get("role") != "primary" or ms.get("natural_record_kind") != "simulated_event":
            fail(f"manifest {sid}: role/natural_record_kind")
        print(f"verify series {sid}: samples={n} values={v} bytes={nb}")
    all_values = sum(t[1] for t in tot.values())
    all_bytes = sum(t[2] for t in tot.values())
    if (all_values, all_bytes) != (RECIPE_VALUES, RECIPE_BYTES):
        fail(f"recipe totals {all_values}/{all_bytes}")
    print(f"verify ok: events={len(pts)} series={len(SERIES)} samples={len(rows)} values={all_values} "
          f"bytes={all_bytes} points min={min(pts)} max={max(pts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
