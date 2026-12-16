#!/usr/bin/env python3
"""FreeSurfer triangle-surface face extraction for AOMIC-PIOP1 ?h.white files.

FreeSurfer "new" triangle surface layout (big-endian, utils/mrisurf.c):

    3 bytes   magic FF FF FE (TRIANGLE_FILE_MAGIC_NUMBER = -2 as int24)
    text      "created by <user> on <date>\\n\\n"
    int32     nvertices
    int32     nfaces
    float32   nvertices * 3  vertex coordinates (x, y, z) in mm   -> discarded
    int32     nfaces * 3     triangle vertex indices (v0, v1, v2) -> emitted
    ...       optional tag block (TAG_OLD_USEREALRAS, volume geometry, TAG_CMDLINE)

Subcommands:
    selftest         synthetic round-trip of both decoders and all structural checks
    check-downloads  structural validation of every pinned surface (download.sh)
    build            emit one little-endian int32 sample per hemisphere + index
    verify           independent struct-based re-decode, byte comparison, floors

Two independent decoders are used: build uses array('i').frombytes + byteswap,
verify uses struct.unpack('>{n}i') and struct.pack('<{n}i').
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "openneuro_ds002785_aomic_freesurfer_white_faces_i32"
SERIES_ID = "aomic_piop1_white_surface_face_vertex_indices_i32"
KEY_PREFIX = "ds002785/derivatives/freesurfer/"
MAGIC = b"\xff\xff\xfe"
MAX_TRAILING_BYTES = 1 << 20
MAX_DEFECT_EDGES = 32  # per sample, out of ~0.8-1.0 million directed edges
STAMP_TEXT = b"freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a"

EXPECTED_SAMPLES = 120
EXPECTED_SUBJECTS = 60
EXPECTED_VALUES = 100_721_760
EXPECTED_BYTES = 402_887_040
MAX_PRIMARY_BYTES = 1_000_000_000


def read_selection(path: Path):
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["kind", "subject", "key", "bytes", "md5", "nvertices", "nfaces"]:
            raise SystemExit(f"unexpected selection header {header}")
        for line in handle:
            if not line.strip():
                continue
            kind, subject, key, size, md5, nv, nf = line.rstrip("\n").split("\t")
            rows.append({
                "kind": kind, "subject": subject, "key": key, "bytes": int(size),
                "md5": md5, "nvertices": int(nv), "nfaces": int(nf),
            })
    return rows


def surface_rows(rows):
    out = [r for r in rows if r["kind"] in ("white_lh", "white_rh")]
    out.sort(key=lambda r: (r["subject"], r["kind"]))
    return out


def local_path(download_dir: Path, key: str) -> Path:
    if not key.startswith(KEY_PREFIX):
        raise SystemExit(f"unexpected key {key}")
    return download_dir / "freesurfer" / key[len(KEY_PREFIX):]


def parse_layout(raw: bytes):
    """Return (nvertices, nfaces, face_offset, faces_end, comment)."""
    if raw[:3] != MAGIC:
        raise ValueError(f"bad magic {raw[:3].hex()}")
    end = raw.find(b"\n\n", 3)
    if end < 0 or end > 4096:
        raise ValueError("missing 'created by' comment terminator")
    comment = raw[3:end]
    if not comment.startswith(b"created by "):
        raise ValueError(f"unexpected comment {comment[:40]!r}")
    offset = end + 2
    nv, nf = struct.unpack_from(">ii", raw, offset)
    coord_offset = offset + 8
    face_offset = coord_offset + 12 * nv
    faces_end = face_offset + 12 * nf
    return nv, nf, face_offset, faces_end, comment.decode("ascii", "replace")


def decode_faces_array(raw: bytes, face_offset: int, nf: int) -> array:
    """Decoder A (build): big-endian int32 via array + byteswap."""
    faces = array("i")
    if faces.itemsize != 4:
        raise SystemExit("array('i') is not 32-bit on this platform")
    faces.frombytes(raw[face_offset:face_offset + 12 * nf])
    if sys.byteorder == "little":
        faces.byteswap()
    return faces


def decode_faces_struct(raw: bytes, face_offset: int, nf: int):
    """Decoder B (verify): struct big-endian unpack."""
    return struct.unpack_from(f">{3 * nf}i", raw, face_offset)


def check_topology(faces, nv: int, nf: int, max_defects: int = MAX_DEFECT_EDGES) -> dict:
    """Structural checks on a flattened face array; raise ValueError on failure.

    - nf == 2*nv - 4 (Euler characteristic 2 for a closed triangulated sphere)
    - 0 <= index < nv, no repeated vertex within a face
    - every vertex referenced by at least one face
    - (near-)consistently oriented closed 2-manifold: every directed edge (a->b)
      occurs once and its reverse (b->a) also occurs. Real FreeSurfer output can
      carry a handful of local orientation defects (AOMIC sub-0091 rh.white has
      6 duplicated + 6 unpaired directed edges out of ~900k), so at most
      `max_defects` duplicated and at most `max_defects` unpaired directed edges
      are tolerated and reported; max_defects=0 is the strict manifold test.
    """
    if len(faces) != 3 * nf:
        raise ValueError(f"face array length {len(faces)} != 3*nf {3 * nf}")
    if nf != 2 * nv - 4:
        raise ValueError(f"Euler check failed: nv={nv} nf={nf}")
    lo = min(faces)
    hi = max(faces)
    if lo < 0 or hi >= nv:
        raise ValueError(f"index out of range [{lo}, {hi}] for nv={nv}")
    seen = bytearray(nv)
    directed = set()
    add = directed.add
    for i in range(0, 3 * nf, 3):
        a, b, c = faces[i], faces[i + 1], faces[i + 2]
        if a == b or b == c or a == c:
            raise ValueError(f"degenerate face {i // 3}: {(a, b, c)}")
        seen[a] = seen[b] = seen[c] = 1
        add(a * nv + b)
        add(b * nv + c)
        add(c * nv + a)
    duplicated = 3 * nf - len(directed)
    if duplicated > max_defects:
        raise ValueError(f"duplicated directed edges: {duplicated} > tolerated {max_defects}")
    unreferenced = nv - sum(seen)
    if unreferenced:
        raise ValueError(f"{unreferenced} vertices are not referenced by any face")
    unpaired = 0
    for edge in directed:
        a, b = divmod(edge, nv)
        if b * nv + a not in directed:
            unpaired += 1
            if unpaired > max_defects:
                raise ValueError(f"open or inconsistently oriented edges > tolerated {max_defects} (e.g. {a}->{b})")
    undirected = (len(directed) - unpaired) // 2 + unpaired
    return {"min": lo, "max": hi, "edges": undirected,
            "dup_directed_edges": duplicated, "unpaired_directed_edges": unpaired}


def sequence_stats(faces) -> dict:
    """Ordering diagnostics: |delta| between consecutive stored values."""
    n = len(faces)
    small = 0
    zero = 0
    prev = faces[0]
    for i in range(1, n):
        cur = faces[i]
        d = cur - prev
        if d == 0:
            zero += 1
        if -1024 <= d <= 1024:
            small += 1
        prev = cur
    return {"delta_abs_le_1024_frac": round(small / (n - 1), 6), "delta_zero_frac": round(zero / (n - 1), 6)}


def load_surface(path: Path, row: dict) -> tuple[bytes, int, int, int, int, str]:
    raw = path.read_bytes()
    if len(raw) != row["bytes"]:
        raise ValueError(f"{path}: size {len(raw)} != pinned {row['bytes']}")
    nv, nf, face_offset, faces_end, comment = parse_layout(raw)
    if nv != row["nvertices"] or nf != row["nfaces"]:
        raise ValueError(f"{path}: header nv={nv} nf={nf} != pinned {row['nvertices']}/{row['nfaces']}")
    trailing = len(raw) - faces_end
    if trailing < 0:
        raise ValueError(f"{path}: truncated, faces end at {faces_end} > size {len(raw)}")
    if trailing > MAX_TRAILING_BYTES:
        raise ValueError(f"{path}: implausible trailing tag block {trailing} bytes")
    return raw, nv, nf, face_offset, trailing, comment


def cmd_check_downloads(args) -> int:
    rows = read_selection(args.selection)
    surfaces = surface_rows(rows)
    stamps = [r for r in rows if r["kind"] == "build_stamp"]
    if len(surfaces) != EXPECTED_SAMPLES or len(stamps) != EXPECTED_SUBJECTS:
        raise SystemExit(f"selection has {len(surfaces)} surfaces / {len(stamps)} stamps")
    for row in stamps:
        text = local_path(args.download_dir, row["key"]).read_bytes().strip()
        if text != STAMP_TEXT:
            raise SystemExit(f"{row['subject']}: unexpected build stamp {text!r}")
    digests: dict[str, str] = {}
    for n, row in enumerate(surfaces, 1):
        path = local_path(args.download_dir, row["key"])
        try:
            raw, nv, nf, face_offset, trailing, _ = load_surface(path, row)
            faces = decode_faces_array(raw, face_offset, nf)
            info = check_topology(faces, nv, nf)
        except ValueError as exc:
            raise SystemExit(f"FATAL: {row['key']}: {exc}")
        if info["dup_directed_edges"] or info["unpaired_directed_edges"]:
            print(f"note: {row['key']}: tolerated local orientation defects dup={info['dup_directed_edges']} "
                  f"unpaired={info['unpaired_directed_edges']}", flush=True)
        digest = hashlib.sha256(faces.tobytes()).hexdigest()
        if digest in digests:
            raise SystemExit(f"FATAL: {row['key']} topology identical to {digests[digest]}")
        digests[digest] = row["key"]
        if n % 20 == 0:
            print(f"checked {n}/{len(surfaces)} last={row['subject']} {row['kind']} nv={nv} nf={nf} "
                  f"max={info['max']} trailing={trailing}", flush=True)
    print(f"check-downloads ok surfaces={len(surfaces)} stamps={len(stamps)} distinct_topologies={len(digests)}")
    return 0


def cmd_build(args) -> int:
    rows = surface_rows(read_selection(args.selection))
    series_dir = args.samples_dir / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*.bin"):
        stale.unlink()
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    digests: dict[str, str] = {}
    total_values = 0
    total_bytes = 0
    for row in rows:
        path = local_path(args.download_dir, row["key"])
        raw, nv, nf, face_offset, trailing, comment = load_surface(path, row)
        faces = decode_faces_array(raw, face_offset, nf)
        info = check_topology(faces, nv, nf)
        payload = faces.tobytes()  # host order; little-endian enforced below
        if sys.byteorder != "little":
            swapped = array("i", faces)
            swapped.byteswap()
            payload = swapped.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            raise SystemExit(f"FATAL: duplicate topology {row['key']} == {digests[digest]}")
        digests[digest] = row["key"]
        hemi = row["kind"].split("_")[1]
        name = f"{row['subject']}_{hemi}.white.faces.i32le.bin"
        out = series_dir / name
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        tmp.replace(out)
        stats = sequence_stats(faces)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(args.data_root)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(faces),
            "sample_geometry": "nfaces x 3 triangle vertex indices, row-major (v0,v1,v2 per face)",
            "subject": row["subject"],
            "hemisphere": hemi,
            "source_key": row["key"],
            "source_bytes": row["bytes"],
            "source_md5": row["md5"],
            "nvertices": nv,
            "nfaces": nf,
            "edges": info["edges"],
            "dup_directed_edges": info["dup_directed_edges"],
            "unpaired_directed_edges": info["unpaired_directed_edges"],
            "min": info["min"],
            "max": info["max"],
            "trailing_tag_bytes": trailing,
            "sha256": digest,
            **stats,
        })
        total_values += len(faces)
        total_bytes += len(payload)
        print(f"{row['subject']} {hemi} nv={nv} nf={nf} values={len(faces)} max={info['max']} "
              f"small_delta={stats['delta_abs_le_1024_frac']}", flush=True)
    tmp_index = args.index.with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for entry in index_rows:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    tmp_index.replace(args.index)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "subjects": len({r["subject"] for r in index_rows}),
        "values": total_values,
        "bytes": total_bytes,
        "nvertices_min": min(r["nvertices"] for r in index_rows),
        "nvertices_max": max(r["nvertices"] for r in index_rows),
        "value_max": max(r["max"] for r in index_rows),
        "distinct_topologies": len(digests),
        "samples_with_orientation_defects": sum(
            1 for r in index_rows if r["dup_directed_edges"] or r["unpaired_directed_edges"]),
    }
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    if (len(index_rows), total_values, total_bytes) != (EXPECTED_SAMPLES, EXPECTED_VALUES, EXPECTED_BYTES):
        raise SystemExit("FATAL: realized output differs from the pinned scope")
    return 0


def cmd_verify(args) -> int:
    rows = surface_rows(read_selection(args.selection))
    by_key = {r["key"]: r for r in rows}
    entries = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(entries) != EXPECTED_SAMPLES:
        raise SystemExit(f"index has {len(entries)} rows, expected {EXPECTED_SAMPLES}")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    seen_keys = set()
    digests = set()
    total_values = 0
    total_bytes = 0
    sizes = []
    defect_samples = []
    for entry in entries:
        for key in required:
            if key not in entry:
                raise SystemExit(f"index row missing {key}: {entry.get('sample_path')}")
        if (entry["dataset_id"], entry["series_id"], entry["numeric_kind"], entry["bit_width"],
                entry["endianness"], entry["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            raise SystemExit(f"bad index typing: {entry}")
        row = by_key.get(entry["source_key"])
        if row is None or entry["source_key"] in seen_keys:
            raise SystemExit(f"index source not pinned or duplicated: {entry['source_key']}")
        seen_keys.add(entry["source_key"])
        raw = local_path(args.download_dir, row["key"]).read_bytes()
        if len(raw) != row["bytes"] or hashlib.md5(raw).hexdigest() != row["md5"]:
            raise SystemExit(f"source changed since pinning: {row['key']}")
        # Independent header parse (struct, fixed reads) rather than parse_layout.
        if raw[0:3] != MAGIC:
            raise SystemExit(f"bad magic {row['key']}")
        nl = raw.index(b"\n", 3)
        if raw[nl + 1:nl + 2] != b"\n":
            raise SystemExit(f"comment line not followed by blank line: {row['key']}")
        nv, nf = struct.unpack(">2i", raw[nl + 2:nl + 10])
        face_offset = nl + 10 + 12 * nv
        if (nv, nf) != (row["nvertices"], row["nfaces"]) or face_offset + 12 * nf > len(raw):
            raise SystemExit(f"header mismatch {row['key']}")
        faces = decode_faces_struct(raw, face_offset, nf)
        expected_payload = struct.pack(f"<{3 * nf}i", *faces)
        sample = args.data_root / entry["sample_path"]
        data = sample.read_bytes()
        if data != expected_payload:
            raise SystemExit(f"sample bytes differ from independent decode: {sample}")
        if len(data) != entry["sample_size_bytes"] or entry["value_count"] != 3 * nf or len(data) != 12 * nf:
            raise SystemExit(f"size/count mismatch {sample}")
        try:
            info = check_topology(faces, nv, nf)
        except ValueError as exc:
            raise SystemExit(f"topology check failed {sample}: {exc}")
        if info["min"] != entry["min"] or info["max"] != entry["max"]:
            raise SystemExit(f"index min/max mismatch {sample}")
        if (info["dup_directed_edges"], info["unpaired_directed_edges"], info["edges"]) != (
                entry["dup_directed_edges"], entry["unpaired_directed_edges"], entry["edges"]):
            raise SystemExit(f"index edge/defect counts mismatch {sample}")
        if info["dup_directed_edges"] or info["unpaired_directed_edges"]:
            defect_samples.append(f"{entry['subject']}_{entry['hemisphere']}"
                                  f"(dup={info['dup_directed_edges']},unpaired={info['unpaired_directed_edges']})")
        if info["min"] != 0 or info["max"] != nv - 1:
            raise SystemExit(f"index range does not span the vertex set {sample}")
        if info["max"] < 65536:
            raise SystemExit(f"degenerate: indices fit in 16 bits {sample}")
        if data == data[:4] * (len(data) // 4):
            raise SystemExit(f"constant sample {sample}")
        digest = hashlib.sha256(data).hexdigest()
        if digest in digests:
            raise SystemExit(f"duplicate topology {sample}")
        digests.add(digest)
        total_values += entry["value_count"]
        total_bytes += len(data)
        sizes.append(entry["value_count"])
    if seen_keys != set(by_key):
        raise SystemExit(f"index misses pinned surfaces: {sorted(set(by_key) - seen_keys)[:5]}")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if not (total_values >= 10_000 or total_bytes >= 100_000) or median < 1000:
        raise SystemExit("corpus floor not met")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB cap")
    if (total_values, total_bytes) != (EXPECTED_VALUES, EXPECTED_BYTES):
        raise SystemExit(f"realized values/bytes {total_values}/{total_bytes} differ from pinned "
                         f"{EXPECTED_VALUES}/{EXPECTED_BYTES}")
    print(f"verify ok samples={len(entries)} values={total_values} bytes={total_bytes} median_values={median} "
          f"distinct_topologies={len(digests)} orientation_defect_samples={defect_samples}")
    return 0


def make_surface(path: Path, coords, faces, trailing: bytes = b"") -> None:
    nv = len(coords)
    nf = len(faces)
    blob = bytearray(MAGIC)
    blob += b"created by selftest on Thu Jan  1 00:00:00 1970\n\n"
    blob += struct.pack(">ii", nv, nf)
    for xyz in coords:
        blob += struct.pack(">3f", *xyz)
    for tri in faces:
        blob += struct.pack(">3i", *tri)
    blob += trailing
    path.write_bytes(bytes(blob))


def cmd_selftest(_args) -> int:
    # Octahedron: nv=6, nf=8 = 2*6-4, consistently oriented (outward normals).
    coords = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    faces = [(0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4), (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)]
    flat = [i for tri in faces for i in tri]
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "lh.white"
        make_surface(p, coords, faces, trailing=struct.pack(">ii", 2, 1) + b"tag-block")
        raw = p.read_bytes()
        nv, nf, off, end, comment = parse_layout(raw)
        assert (nv, nf) == (6, 8) and comment.startswith("created by"), (nv, nf, comment)
        assert len(raw) - end == 8 + len(b"tag-block")
        a = decode_faces_array(raw, off, nf)
        b = decode_faces_struct(raw, off, nf)
        assert list(a) == flat == list(b), (list(a), list(b))
        assert a.tobytes() == struct.pack(f"<{len(flat)}i", *flat)
        info = check_topology(a, nv, nf)
        assert info == {"min": 0, "max": 5, "edges": 12, "dup_directed_edges": 0,
                        "unpaired_directed_edges": 0}, info
        # Negative cases must be rejected.
        bad_cases = {
            "flipped face": [(0, 4, 2)] + faces[1:],
            "out of range": [(0, 2, 6)] + faces[1:],
            "degenerate": [(0, 0, 4)] + faces[1:],
            "duplicate face": [faces[0]] + faces[:-1],
        }
        for label, bad in bad_cases.items():
            try:
                check_topology([i for tri in bad for i in tri], 6, 8, max_defects=0)
            except ValueError:
                continue
            raise SystemExit(f"selftest: {label} not rejected")
        # Tolerant mode accepts a single flipped face and reports it; a larger
        # defect budget overrun is still rejected.
        flipped = [i for tri in [(0, 4, 2)] + faces[1:] for i in tri]
        tol = check_topology(flipped, 6, 8, max_defects=3)
        assert (tol["dup_directed_edges"], tol["unpaired_directed_edges"]) == (3, 3), tol
        try:
            check_topology(flipped, 6, 8, max_defects=2)
        except ValueError:
            pass
        else:
            raise SystemExit("selftest: defect budget overrun not rejected")
        for label, bad in (("out of range", [(0, 2, 6)] + faces[1:]), ("degenerate", [(0, 0, 4)] + faces[1:])):
            try:
                check_topology([i for tri in bad for i in tri], 6, 8)
            except ValueError:
                continue
            raise SystemExit(f"selftest: {label} not rejected in tolerant mode")
        try:
            check_topology(flat[:-3], 6, 7)
        except ValueError:
            pass
        else:
            raise SystemExit("selftest: Euler violation not rejected")
        try:
            parse_layout(b"\xff\xff\xff" + raw[3:])
        except ValueError:
            pass
        else:
            raise SystemExit("selftest: bad magic not rejected")
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-downloads")
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p = sub.add_parser("build")
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--stats", type=Path, required=True)
    p = sub.add_parser("verify")
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    args = parser.parse_args()
    return {
        "selftest": cmd_selftest,
        "check-downloads": cmd_check_downloads,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
