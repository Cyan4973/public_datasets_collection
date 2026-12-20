#!/usr/bin/env python3
"""Emit one raw little-endian uint32 sample per pinned, CC0-verified package.

usage: build.py <recipe_dir> <data_base>
"""
from __future__ import annotations

import array
import collections
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oa3d  # noqa: E402


def main() -> None:
    recipe, base = sys.argv[1], sys.argv[2]
    did = oa3d.DATASET_ID
    dl = os.path.join(base, "downloads", did)
    out_dir = os.path.join(base, "samples", did, oa3d.SERIES_ID)
    idx_dir = os.path.join(base, "index", did)
    flt_dir = os.path.join(base, "filtered", did)
    rows = oa3d.read_selection(os.path.join(recipe, "selection.tsv"))
    lic = {}
    for line in open(os.path.join(dl, "license_check.tsv"), encoding="utf-8").read().splitlines()[1:]:
        u, rid, st = line.split("\t")
        lic[u] = st
    shutil.rmtree(out_dir, ignore_errors=True)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    skips = collections.Counter()
    seen = {}
    index_rows, prov = [], []
    for r in rows:
        u = r["uuid"]
        if lic.get(u) != "ok":
            skips[f"license_{lic.get(u, 'missing')}"] += 1
            continue
        pdir = os.path.join(dl, "packages", u)
        plan = oa3d.index_plan(oa3d.load_json(os.path.join(pdir, r["gltf_name"])))
        if any(plan[k] != r[k] for k in ("index_offset", "index_length", "index_count", "position_count")):
            raise SystemExit(f"{u}: gltf disagrees with selection.tsv")
        raw = open(os.path.join(pdir, "index_span.bin"), "rb").read()
        if len(raw) != r["index_length"]:
            raise SystemExit(f"{u}: wrong span length")
        a = array.array("I")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        mx, mn = max(a), min(a)
        if mx >= r["position_count"] or len(a) != r["index_count"] or len(a) % 3:
            raise SystemExit(f"{u}: invalid index buffer")
        distinct = len(set(a))
        if distinct < 1000:
            raise SystemExit(f"{u}: degenerate index buffer ({distinct} distinct values)")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            skips["duplicate_index_bytes"] += 1
            continue
        seen[digest] = u
        name = f"{u}.u32le.bin"
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(raw)  # bytes are already little-endian uint32 (glTF mandates LE)
        rel = f"samples/{did}/{oa3d.SERIES_ID}/{name}"
        index_rows.append({
            "dataset_id": did, "series_id": oa3d.SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(a),
            "min": mn, "max": mx, "distinct_values": distinct, "sha256": digest,
            "package_uuid": u, "edan_record_id": r["edan_record_id"],
            "position_count": r["position_count"], "triangle_count": len(a) // 3,
        })
        prov.append((u, r["edan_record_id"], r["title"], r["genus"], r["element"], r["gltf_name"],
                     r["bin_name"], r["bin_etag"], r["index_offset"], r["index_length"],
                     r["position_count"], digest))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(flt_dir, "provenance.tsv"), "w", encoding="utf-8") as fh:
        fh.write("uuid\tedan_record_id\ttitle\tgenus\telement\tgltf_name\tbin_name\tbin_etag\t"
                 "index_offset\tindex_length\tposition_count\tsha256\n")
        for p in prov:
            fh.write("\t".join(str(x) for x in p) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    stats = {
        "selected": len(rows), "emitted": len(index_rows), "skips": dict(skips),
        "total_size_bytes": total, "total_values": total // 4,
        "genera": len({p[3] for p in prov}), "records": len({p[1] for p in prov}),
        "elements": dict(collections.Counter(p[4] for p in prov).most_common()),
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
