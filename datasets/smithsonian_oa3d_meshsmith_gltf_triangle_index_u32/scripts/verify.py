#!/usr/bin/env python3
"""Independent re-derivation and checks of the built samples.

usage: verify.py <recipe_dir> <data_base>

Re-reads each downloaded .gltf with its own parser (not oa3d.index_plan),
re-slices nothing (the span is the whole view) but re-checks it against the
.gltf accessor/bufferView, compares bytes with the emitted sample, and checks
the sample index and manifest totals. Same policy as build: CC0-verified
packages only, no missing values, byte-identical buffers emitted once.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tomllib

DID = "smithsonian_oa3d_meshsmith_gltf_triangle_index_u32"
SERIES = "triangle_index_u32"
REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def gltf_view(path: str) -> tuple[int, int, int, int]:
    doc = json.loads(open(path, "rb").read())
    if doc["asset"]["generator"] != "MeshSmith mesh conversion tool" or doc.get("extensionsUsed"):
        fail(f"{path}: not a plain MeshSmith glTF")
    prim = doc["meshes"][0]["primitives"][0]
    if len(doc["meshes"]) != 1 or len(doc["meshes"][0]["primitives"]) != 1 or prim.get("mode", 4) != 4:
        fail(f"{path}: unexpected mesh layout")
    acc = doc["accessors"][prim["indices"]]
    bv = doc["bufferViews"][acc["bufferView"]]
    if acc["componentType"] != 5125 or acc["type"] != "SCALAR" or "sparse" in acc or bv.get("target") != 34963:
        fail(f"{path}: index accessor is not plain UNSIGNED_INT")
    pos = doc["accessors"][prim["attributes"]["POSITION"]]["count"]
    return bv.get("byteOffset", 0) + acc.get("byteOffset", 0), bv["byteLength"], acc["count"], pos


def main() -> None:
    recipe, base = sys.argv[1], sys.argv[2]
    dl = os.path.join(base, "downloads", DID)
    lines = open(os.path.join(recipe, "selection.tsv"), encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    sel = [dict(zip(hdr, l.split("\t"))) for l in lines[1:]]
    lic = dict(l.split("\t")[0::2] for l in open(os.path.join(dl, "license_check.tsv")).read().splitlines()[1:])
    expected, seen = [], set()
    for r in sel:
        if lic.get(r["uuid"]) != "ok":
            continue
        pdir = os.path.join(dl, "packages", r["uuid"])
        off, blen, count, pos = gltf_view(os.path.join(pdir, r["gltf_name"]))
        if (off, blen, count, pos) != (int(r["index_offset"]), int(r["index_length"]),
                                       int(r["index_count"]), int(r["position_count"])):
            fail(f"{r['uuid']}: gltf view differs from selection")
        if blen != 4 * count or count % 3:
            fail(f"{r['uuid']}: byteLength/count mismatch")
        raw = open(os.path.join(pdir, "index_span.bin"), "rb").read()
        if len(raw) != blen:
            fail(f"{r['uuid']}: span size")
        h = hashlib.sha256(raw).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        expected.append((r["uuid"], raw, pos, h))
    if not expected:
        fail("no samples expected")
    idx_path = os.path.join(base, "index", DID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8")]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, expected {len(expected)}")
    sdir = os.path.join(base, "samples", DID, SERIES)
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(f"{u}.u32le.bin" for u, *_ in expected):
        fail("sample directory contents differ from expectation")
    total = 0
    counts = []
    for row, (u, raw, pos, h) in zip(rows, expected):
        for k in REQ:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DID, SERIES, "uint", 32, "little", 4):
            fail(f"{u}: index typing")
        if row["sample_path"] != f"samples/{DID}/{SERIES}/{u}.u32le.bin":
            fail(f"{u}: sample_path")
        data = open(os.path.join(base, row["sample_path"]), "rb").read()
        if data != raw:
            fail(f"{u}: sample bytes differ from the downloaded index view")
        n = len(data) // 4
        if row["sample_size_bytes"] != len(data) or row["value_count"] != n or row["sha256"] != h:
            fail(f"{u}: index size/count/sha")
        vals = struct.unpack(f"<{n}I", data)
        mn, mx = min(vals), max(vals)
        if mx >= pos:
            fail(f"{u}: index {mx} >= vertex count {pos}")
        if (row["min"], row["max"]) != (mn, mx):
            fail(f"{u}: index min/max")
        distinct = len(set(vals))
        if distinct < 1000 or mn == mx:
            fail(f"{u}: degenerate ({distinct} distinct)")
        if mx < 65536:
            fail(f"{u}: max index fits uint16; not an honest uint32 sample")
        # Topology sanity: no triangle may repeat a vertex more than rarely.
        degenerate = sum(1 for i in range(0, n, 3) if vals[i] == vals[i + 1] or vals[i + 1] == vals[i + 2] or vals[i] == vals[i + 2])
        if degenerate > 0.01 * (n // 3):
            fail(f"{u}: {degenerate} degenerate triangles")
        total += len(data)
        counts.append(n)
    man = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES:
        fail("manifest primary series")
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total // 4 < 10000 or median < 1000 or total > 1_000_000_000:
        fail("floor/cap")
    print(f"verify OK: {len(rows)} samples, {total} bytes, {total // 4} values, median {median} values")


if __name__ == "__main__":
    main()
