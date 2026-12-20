"""Build skin_weight0_f32 samples from the fetched GLB headers and WEIGHTS_0 spans.

Usage: build.py <repo_root> <data_dir>

Local files only. One sample per Objaverse object: component 0 of every
distinct float32 VEC4 WEIGHTS_0 accessor, primitives walked in glTF
meshes[*].primitives[*] order, 4-byte words copied unchanged.
"""
import gzip
import hashlib
import json
import math
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glbskin  # noqa: E402

DATASET_ID = "objaverse_sketchfab_gltf_skin_weight0_f32"
SERIES_ID = "skin_weight0_f32"
SUM_TOL = 1e-5
RIGID_SHARE_MAX = 0.95
MIN_DISTINCT = 8
LICENSE_NAMES = {"by": "CC-BY-4.0", "cc0": "CC0-1.0"}


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def model_weights(dl, shard, uid):
    buf = open(f"{dl}/headers/{shard}/{uid}.glbhead", "rb").read()
    total, jlen, blen, doc = glbskin.parse_head(buf)
    status, spans, vertices = glbskin.plan(doc, total, jlen, blen)
    if status != "ok":
        raise SystemExit(f"{uid}: header plan is {status} but download recorded ok")
    words = bytearray()
    vecs = []
    for acc, off, length, count, stride in spans:
        span = open(f"{dl}/spans/{shard}/{uid}/a{acc}.bin", "rb").read()
        for i, v in enumerate(glbskin.read_vec4(span, count, stride)):
            vecs.append(v)
            words += span[i * stride:i * stride + 4]
    return total, vertices, len(spans), bytes(words), vecs


def classify(vecs):
    """Return (reason or None, stats) for one model's (w0..w3) tuples."""
    max_dev = 0.0
    viol = 0
    bad = 0
    for v in vecs:
        if not all(math.isfinite(x) and 0.0 <= x <= 1.0 for x in v):
            bad += 1
            continue
        if v[0] < v[1] or v[0] < v[2] or v[0] < v[3]:
            viol += 1
        d = abs(v[0] + v[1] + v[2] + v[3] - 1.0)
        if d > max_dev:
            max_dev = d
    w0 = [v[0] for v in vecs]
    n = len(w0)
    ones = sum(1 for x in w0 if x == 1.0)
    stats = {
        "vertices": n,
        "non_finite_or_out_of_range": bad,
        "sort_violations": viol,
        "max_abs_sum_minus_1": max_dev,
        "one_share": ones / n,
        "distinct_values": len(set(w0)),
    }
    if bad:
        return "weight_out_of_range", stats
    if viol:
        return "not_descending_sorted", stats
    if max_dev > SUM_TOL:
        return "not_normalized", stats
    if ones / n >= RIGID_SHARE_MAX:
        return "degenerate_rigid_rig", stats
    if stats["distinct_values"] < MIN_DISTINCT:
        return "degenerate_few_values", stats
    return None, stats


def main():
    repo_root, base = sys.argv[1], sys.argv[2]
    dl = f"{base}/downloads/{DATASET_ID}"
    out_dir = f"{base}/samples/{DATASET_ID}/{SERIES_ID}"
    idx_dir = f"{base}/index/{DATASET_ID}"
    flt_dir = f"{base}/filtered/{DATASET_ID}"
    for d in (out_dir,):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(flt_dir, exist_ok=True)

    sel_lines = open(f"{dl}/selection.tsv").read().splitlines()
    cols = sel_lines[0].split("\t")
    sel = [dict(zip(cols, l.split("\t"))) for l in sel_lines[1:] if l]
    download_status = {}
    for r in sel:
        download_status[r["status"]] = download_status.get(r["status"], 0) + 1

    meta = {}
    for shard in sorted({r["shard"] for r in sel}):
        with gzip.open(f"{dl}/metadata/{shard}.json.gz", "rb") as fh:
            meta[shard] = json.load(fh)

    rows, skips, attribution = [], [], []
    total_values = total_ones = 0
    all_distinct = set()
    seen_sha = {}  # sha256 of component-0 words -> first uid (selection order)
    for r in sel:
        if r["status"] != "ok":
            continue
        shard, uid = r["shard"], r["uid"]
        obj = meta[shard][uid]
        if obj["license"] not in LICENSE_NAMES or not obj.get("animationCount"):
            raise SystemExit(f"{uid}: selected object fails the license/animation filter")
        total, vertices, naccs, words, vecs = model_weights(dl, shard, uid)
        if total != int(r["glb_size"]) or vertices != int(r["weights0_vertices"]):
            raise SystemExit(f"{uid}: header disagrees with selection.tsv")
        reason, stats = classify(vecs)
        if reason:
            skips.append({"shard": shard, "uid": uid, "reason": reason, **stats})
            continue
        sha = hashlib.sha256(words).hexdigest()
        if sha in seen_sha:
            skips.append({"shard": shard, "uid": uid, "reason": "duplicate_of_earlier_sample",
                          "duplicate_of": seen_sha[sha], "vertices": stats["vertices"],
                          "one_share": stats["one_share"], "distinct_values": stats["distinct_values"]})
            continue
        seen_sha[sha] = uid
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{shard}_{uid}.bin"
        with open(f"{base}/{rel}", "wb") as fh:
            fh.write(words)
        vals = struct.unpack(f"<{len(words) // 4}f", words)
        total_values += len(vals)
        total_ones += sum(1 for x in vals if x == 1.0)
        all_distinct.update(words[i:i + 4] for i in range(0, len(words), 4))
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(words),
            "value_count": len(vals),
            "min": min(vals),
            "max": max(vals),
            "sha256": sha,
            "source_uid": uid,
            "source_shard": shard,
            "license": LICENSE_NAMES[obj["license"]],
            "weights0_accessors": naccs,
            "one_share": round(stats["one_share"], 6),
            "distinct_values": stats["distinct_values"],
        })
        user = obj.get("user") or {}
        attribution.append((uid, obj.get("name", "").replace("\t", " ").replace("\n", " "),
                            user.get("username", ""), user.get("displayName", "").replace("\t", " "),
                            user.get("profileUrl", ""), obj["license"], LICENSE_NAMES[obj["license"]],
                            obj.get("viewerUrl", ""), shard))

    if not rows:
        raise SystemExit("no samples emitted")
    with open(f"{idx_dir}/samples.jsonl.part", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(f"{idx_dir}/samples.jsonl.part", f"{idx_dir}/samples.jsonl")
    with open(f"{flt_dir}/attribution.tsv", "w") as fh:
        fh.write("uid\tname\tauthor_username\tauthor_display_name\tauthor_profile_url\tlicense_field\tlicense_spdx\tsketchfab_url\tshard\n")
        for a in attribution:
            fh.write("\t".join(a) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    reasons = {}
    for s in skips:
        reasons[s["reason"]] = reasons.get(s["reason"], 0) + 1
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "candidates": len(sel),
        "download_status_counts": download_status,
        "build_skip_counts": reasons,
        "build_skips": skips,
        "duplicate_groups": len({s["duplicate_of"] for s in skips if s["reason"] == "duplicate_of_earlier_sample"}),
        "samples": len(rows),
        "total_values": total_values,
        "total_bytes": 4 * total_values,
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_values": counts[0],
        "max_values": counts[-1],
        "series_one_share": total_ones / total_values,
        "series_distinct_words": len(all_distinct),
        "licenses": {k: sum(1 for r in rows if r["license"] == k) for k in sorted({r["license"] for r in rows})},
    }
    with open(f"{flt_dir}/ingest_stats.json", "w") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "build_skips"}, indent=1))


if __name__ == "__main__":
    main()
