#!/usr/bin/env python3
"""Build one little-endian uint32 sample of revision save times per article.

Usage: build_samples.py <DATA_ROOT> <RECIPE_DIR>

Local files only: scripts/pages.tsv and downloads/<id>/histories/<pageid>.jsonl.
Each ISO-8601 'Z' timestamp is converted to Unix seconds with
calendar.timegm and written unchanged, in API (rvdir=newer) order. Equal
consecutive timestamps are legal and kept. Revisions whose timestamp is
hidden (no 'timestamp' key) are skipped and counted.

Two deterministic sample-level exclusion rules are then applied in
ascending Mostrevisions rank order (values inside kept samples are never
edited): repeated_import drops a page whose equal-consecutive fraction
exceeds 0.05; copied_history drops a page if >= 20% of its distinct
timestamps already occur in earlier kept pages (dewiki history imports on
article splits). Every dropped page is recorded in build_stats.json.
"""
import array
import calendar
import collections
import hashlib
import json
import os
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

D = common.DATASET_ID


def to_seconds(ts):
    if len(ts) != 20 or ts[4] != "-" or ts[10] != "T" or ts[19] != "Z":
        raise SystemExit(f"malformed timestamp {ts!r}")
    return calendar.timegm((int(ts[0:4]), int(ts[5:7]), int(ts[8:10]),
                            int(ts[11:13]), int(ts[14:16]), int(ts[17:19])))


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    pages = common.read_pages(os.path.join(recipe_dir, "scripts", "pages.tsv"))
    hist_dir = os.path.join(data_root, "downloads", D, "histories")
    out_dir = os.path.join(data_root, "samples", D, common.SERIES_ID)
    idx_dir = os.path.join(data_root, "index", D)
    filt_dir = os.path.join(data_root, "filtered", D)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    if sys.byteorder != "little":
        raise SystemExit("this build assumes a little-endian host for array.tobytes")
    rank_to_pageid = {}
    parsed = []
    for rank, pageid, value, title in sorted(pages):
        path = os.path.join(hist_dir, f"{pageid}.jsonl")
        vals = array.array("I")
        hidden = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if "error" in d:
                    raise SystemExit(f"{path}: error response")
                (p,) = d["query"]["pages"]
                if p["pageid"] != pageid or p["ns"] != 0:
                    raise SystemExit(f"{path}: wrong page block")
                for r in p["revisions"]:
                    ts = r.get("timestamp")
                    if ts is None:
                        hidden += 1
                        continue
                    vals.append(to_seconds(ts))
        n = len(vals)
        if n < common.MIN_VALUES_PER_PAGE:
            raise SystemExit(f"page {pageid}: {n} values < {common.MIN_VALUES_PER_PAGE}")
        eq = 0
        for i in range(1, n):
            if vals[i] < vals[i - 1]:
                raise SystemExit(f"page {pageid}: timestamps decrease at {i}")
            if vals[i] == vals[i - 1]:
                eq += 1
        if vals[0] < common.MIN_S or vals[-1] > common.CUTOFF_S:
            raise SystemExit(f"page {pageid}: values outside [{common.MIN_S}, {common.CUTOFF_S}]")
        parsed.append((rank, pageid, value, title, vals, hidden, eq))

    # Sample-level exclusion rules, in ascending Mostrevisions rank order.
    # Values inside a kept sample are never edited.
    dropped = []
    kept = []
    union = set()
    owner = {}  # timestamp -> list of kept ranks containing it
    for rank, pageid, value, title, vals, hidden, eq in parsed:
        n = len(vals)
        eq_frac = eq / n
        if eq_frac > common.MAX_EQUAL_CONSECUTIVE_FRAC:
            dropped.append({"rank": rank, "pageid": pageid, "title": title,
                            "rule": "repeated_import", "values": n,
                            "equal_consecutive": eq, "eq_fraction": round(eq_frac, 6)})
            continue
        s = set(vals)
        inter = s & union
        overlap = len(inter) / len(s)
        if overlap >= common.MAX_COPIED_OVERLAP_FRAC:
            cnt = collections.Counter()
            for t in inter:
                cnt.update(owner[t])
            best_rank, best_n = min(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
            dropped.append({"rank": rank, "pageid": pageid, "title": title,
                            "rule": "copied_history", "values": n,
                            "distinct_values": len(s), "overlap_fraction": round(overlap, 6),
                            "max_overlap_kept_rank": best_rank,
                            "max_overlap_kept_pageid": rank_to_pageid[best_rank],
                            "max_overlap_kept_shared_values": best_n})
            continue
        union |= s
        for t in s:
            owner.setdefault(t, []).append(rank)
        kept.append((rank, pageid, value, title, vals, hidden, eq))
        rank_to_pageid[rank] = pageid
    del owner, union

    rows = []
    stats = {"pinned_pages": len(parsed), "pages": 0, "values": 0,
             "revisions_without_timestamp": 0, "equal_consecutive_timestamps": 0,
             "rules": {"repeated_import": f"drop if equal_consecutive/n > {common.MAX_EQUAL_CONSECUTIVE_FRAC}",
                       "copied_history": f"in rank order, drop if |set(v) & union(kept)|/|set(v)| >= {common.MAX_COPIED_OVERLAP_FRAC}"},
             "dropped_counts": {"repeated_import": sum(d["rule"] == "repeated_import" for d in dropped),
                                "copied_history": sum(d["rule"] == "copied_history" for d in dropped)},
             "dropped": dropped, "per_page": []}
    for rank, pageid, value, title, vals, hidden, eq in kept:
        n = len(vals)
        lo, hi = vals[0], vals[-1]
        blob = vals.tobytes()
        name = f"r{rank:04d}_p{pageid}.bin"
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(blob)
        rows.append({
            "dataset_id": D,
            "series_id": common.SERIES_ID,
            "sample_path": f"samples/{D}/{common.SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": n,
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(blob).hexdigest(),
            "source_pageid": pageid,
            "source_title": title,
            "mostrevisions_rank": rank,
            "mostrevisions_value": value,
            "revisions_without_timestamp": hidden,
        })
        stats["pages"] += 1
        stats["values"] += n
        stats["revisions_without_timestamp"] += hidden
        stats["equal_consecutive_timestamps"] += eq
        stats["per_page"].append({"rank": rank, "pageid": pageid, "values": n, "hidden": hidden,
                                  "equal_consecutive": eq})
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    stats["median_values"] = vc[len(vc) // 2]
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print(f"pinned={stats['pinned_pages']} dropped={stats['dropped_counts']} "
          f"samples={stats['pages']} values={stats['values']} bytes={stats['total_bytes']} "
          f"median_values={stats['median_values']} hidden={stats['revisions_without_timestamp']} "
          f"equal_consecutive={stats['equal_consecutive_timestamps']}")


if __name__ == "__main__":
    main()
