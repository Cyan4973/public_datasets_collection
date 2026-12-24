#!/usr/bin/env python3
"""Build chembl37_target_ic50_standard_value_nm_f64 from local REST pages only.

One sample per pinned target: every IC50 '=' nM activity of that target in
activity_id order, minus rows ChEMBL itself flags in data_validity_comment,
each decimal standard_value parsed with float() and packed as '<d'.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import struct

DATASET_ID = "chembl37_target_ic50_standard_value_nm_f64"
SERIES_ID = DATASET_ID
LIMIT = 1000
EXCLUDED_COMMENTS = {"Outside typical range", "Potential transcription error"}
KEPT_COMMENTS = {None, "Manually validated"}
LICENSE_SHA256 = "f0c22ca33207ad8a85129a71f1454fcf8f2f71c99e68da5da01538210fa3ffba"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_targets(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            tid, total, org, name = line.rstrip("\n").split("\t")
            out.append((tid, int(total), org, name))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    pages = os.path.join(dl, "pages")

    with open(os.path.join(dl, "status.json"), encoding="utf-8") as fh:
        status = json.load(fh)
    if status.get("chembl_db_version") != "ChEMBL_37":
        raise SystemExit(f"FATAL: local status.json is {status.get('chembl_db_version')}")
    if sha256_file(os.path.join(dl, "LICENSE")) != LICENSE_SHA256:
        raise SystemExit("FATAL: local LICENSE does not match pinned CC BY-SA 3.0 file")

    targets = read_targets(os.path.join(args.recipe_dir, "scripts", "targets.tsv"))
    if len(targets) != 100:
        raise SystemExit(f"FATAL: {len(targets)} pinned targets, expected 100")

    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    for d in (sample_dir, filt_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(sample_dir)
    os.makedirs(os.path.join(filt_dir, "activity_ids"))
    os.makedirs(index_dir, exist_ok=True)

    rows_out = []
    stats = {"targets": [], "source_rows": 0, "kept": 0, "excluded": {}}
    for tid, total, org, name in targets:
        ids, vals = [], []
        excluded = {}
        prev = -1
        src = 0
        for p in range((total + LIMIT - 1) // LIMIT):
            with open(os.path.join(pages, tid, f"{p * LIMIT:06d}.json"), "rb") as fh:
                doc = json.load(fh)
            if doc["page_meta"]["total_count"] != total:
                raise SystemExit(f"FATAL {tid}: total_count drift in page {p}")
            for a in doc["activities"]:
                src += 1
                aid = a["activity_id"]
                if aid <= prev:
                    raise SystemExit(f"FATAL {tid}: activity_id order broken at {aid}")
                prev = aid
                dvc = a["data_validity_comment"]
                if dvc in EXCLUDED_COMMENTS:
                    excluded[dvc] = excluded.get(dvc, 0) + 1
                    continue
                if dvc not in KEPT_COMMENTS:
                    raise SystemExit(f"FATAL {tid}: unknown data_validity_comment {dvc!r}")
                sv = a["standard_value"]
                if sv is None:
                    raise SystemExit(f"FATAL {tid}: null standard_value at activity {aid}")
                v = float(sv)
                if not math.isfinite(v) or v <= 0.0:
                    raise SystemExit(f"FATAL {tid}: unflagged non-positive/non-finite IC50 {sv!r} at {aid}")
                ids.append(aid)
                vals.append(v)
        if src != total:
            raise SystemExit(f"FATAL {tid}: {src} source rows != pinned {total}")
        payload = struct.pack(f"<{len(vals)}d", *vals)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{tid}.bin")
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(payload)
        with open(os.path.join(filt_dir, "activity_ids", f"{tid}.txt"), "w", encoding="ascii") as fh:
            fh.write("\n".join(map(str, ids)) + "\n")
        stored = struct.unpack(f"<{len(vals)}d", payload)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "target_chembl_id": tid,
            "target_organism": org,
            "target_pref_name": name,
            "chembl_release": "ChEMBL_37",
            "source_row_count": total,
            "excluded_flagged_count": sum(excluded.values()),
            "first_activity_id": ids[0],
            "last_activity_id": ids[-1],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        stats["targets"].append({"target_chembl_id": tid, "source_rows": total,
                                 "kept": len(vals), "excluded": excluded})
        stats["source_rows"] += total
        stats["kept"] += len(vals)
        for k, n in excluded.items():
            stats["excluded"][k] = stats["excluded"].get(k, 0) + n

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows_out)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows_out)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1)
    print(f"build ok: samples={stats['sample_count']} values={stats['kept']} "
          f"bytes={stats['total_size_bytes']} source_rows={stats['source_rows']} excluded={stats['excluded']}")


if __name__ == "__main__":
    main()
