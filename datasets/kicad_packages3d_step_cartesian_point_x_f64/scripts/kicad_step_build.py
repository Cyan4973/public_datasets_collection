#!/usr/bin/env python3
"""Build kicad_packages3d_step_cartesian_point_x_f64 from local STEP files.

For every pinned file (scripts/eligible_step_files.tsv, sorted by repository
path) the model is kept whole when:
  1. the local file has the pinned size,
  2. its FILE_NAME header carries the KiCad/OCCT generator triple,
  3. every LENGTH_UNIT is SI_UNIT(.MILLI.,.METRE.),
  4. every CARTESIAN_POINT is a simple 3-D instance with finite REAL values,
  5. it has at least MIN_POINTS points, and
  6. its xyz float64 bytes are not an exact duplicate of a kept model.
Three primary series are derived per kept model, in STEP entity (file) order:
X (cartesian_point_x_mm_f64), Y (cartesian_point_y_mm_f64) and Z
(cartesian_point_z_mm_f64), each a raw little-endian float64 array. Each
series is then deduplicated independently: a series sample whose exact bytes
(sha256) equal an earlier kept sample of the same series (sorted path order,
first kept) is not written, and is counted as skip_series_duplicate.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step_header  # noqa: E402
import step_points  # noqa: E402

DATASET_ID = "kicad_packages3d_step_cartesian_point_x_f64"
MIN_POINTS = 1000
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_KEPT_MODELS = 300  # sanity floor; the pinned population yields far more
SERIES = [("cartesian_point_x_mm_f64", 0), ("cartesian_point_y_mm_f64", 1),
          ("cartesian_point_z_mm_f64", 2)]


def sample_name(path):
    d, f = path.split("/", 1)
    stem = d[:-len(".3dshapes")] + "__" + f[:-len(".step")]
    return re.sub(r"[^A-Za-z0-9._-]", "_", stem) + ".bin"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    step_dir = os.path.join(root, "downloads", DATASET_ID, "step")
    samples_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (samples_root, index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(samples_root, sid))
    os.makedirs(index_dir)
    os.makedirs(filtered_dir, exist_ok=True)

    rows = []
    with open(os.path.join(a.recipe_dir, "scripts", "eligible_step_files.tsv")) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        assert hdr == ["path", "blob_oid", "size_bytes"], hdr
        for line in fh:
            p, oid, size = line.rstrip("\n").split("\t")
            rows.append((p, oid, int(size)))
    rows.sort(key=lambda r: r[0])

    stats = {"pinned_files": len(rows), "kept": 0, "skip_below_min_points": 0,
             "skip_header": 0, "skip_unit": 0, "skip_parse": 0, "skip_duplicate": 0,
             "kept_points": 0, "kept_by_directory": {}, "parse_errors": [],
             "skip_series_duplicate": {sid: 0 for sid, _ in SERIES}}
    seen = {}
    seen_series = {sid: {} for sid, _ in SERIES}
    names = set()
    index = []
    total = 0
    for p, oid, size in rows:
        fpath = os.path.join(step_dir, p)
        if not os.path.isfile(fpath) or os.path.getsize(fpath) != size:
            raise SystemExit(f"FATAL: missing or wrong-size local file {fpath}; run download.sh")
        text = open(fpath, "rb").read().decode("latin-1")
        if not step_header.is_kicad_occt(step_header.parse_file_name(text[:65536])):
            stats["skip_header"] += 1
            continue
        try:
            pts, unit_ok, n_tok = step_points.parse_model(text)
            if n_tok != len(pts):
                raise step_points.StepError(f"token count {n_tok} != parsed {len(pts)}")
        except step_points.StepError as e:
            stats["skip_parse"] += 1
            stats["parse_errors"].append(f"{p}: {e}")
            continue
        if not unit_ok:
            stats["skip_unit"] += 1
            continue
        if len(pts) < MIN_POINTS:
            stats["skip_below_min_points"] += 1
            continue
        n = len(pts)
        flat = struct.pack(f"<{3 * n}d", *[v for q in pts for v in q])
        digest = hashlib.sha256(flat).hexdigest()
        if digest in seen:
            stats["skip_duplicate"] += 1
            continue
        if total + len(SERIES) * 8 * n > MAX_PRIMARY_BYTES:
            raise SystemExit("FATAL: primary output would exceed 1,000,000,000 bytes")
        seen[digest] = p
        name = sample_name(p)
        if name in names:
            raise SystemExit(f"FATAL: sample name collision {name}")
        names.add(name)
        for sid, axis in SERIES:
            vals = [q[axis] for q in pts]
            blob = struct.pack(f"<{n}d", *vals)
            sdig = hashlib.sha256(blob).hexdigest()
            if sdig in seen_series[sid]:
                stats["skip_series_duplicate"][sid] += 1
                continue
            seen_series[sid][sdig] = p
            rel = f"samples/{DATASET_ID}/{sid}/{name}"
            with open(os.path.join(root, rel), "wb") as out:
                out.write(blob)
            stored = struct.unpack(f"<{n}d", blob)
            index.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(blob), "value_count": n,
                "min": min(stored), "max": max(stored),
                "source_path": p, "source_blob_oid": oid, "source_size_bytes": size,
            })
            total += len(blob)
        stats["kept"] += 1
        stats["kept_points"] += n
        d = p.split("/")[0]
        stats["kept_by_directory"][d] = stats["kept_by_directory"].get(d, 0) + 1

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["primary_bytes"] = total
    for sid, _ in SERIES:
        rs = [r for r in index if r["series_id"] == sid]
        stats[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                      "value_count": sum(r["value_count"] for r in rs)}
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    summary = {k: v for k, v in stats.items() if k not in ("kept_by_directory", "parse_errors")}
    print(json.dumps(summary, sort_keys=True))
    print(f"directories_with_kept_models={len(stats['kept_by_directory'])}")
    if stats["parse_errors"]:
        print("parse_errors (first 10):", *stats["parse_errors"][:10], sep="\n  ")
    if stats["kept"] < MIN_KEPT_MODELS:
        raise SystemExit(f"FATAL: only {stats['kept']} kept models (< {MIN_KEPT_MODELS}); incomplete download?")


if __name__ == "__main__":
    main()
