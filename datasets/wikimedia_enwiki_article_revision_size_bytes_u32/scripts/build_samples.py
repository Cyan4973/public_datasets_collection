#!/usr/bin/env python3
"""Build one little-endian uint32 sample of revision sizes per article.

Usage: build_samples.py <DATA_ROOT> <RECIPE_DIR>

Local files only: scripts/pages.tsv and downloads/<id>/histories/<pageid>.jsonl.
Each revision's integer 'size' (MediaWiki rev_len, bytes of wikitext after
the save) is written unchanged, in API (rvdir=newer, chronological) order.
Revisions without a 'size' key are skipped and counted. Size 0 (a blanked
page) is a real value and is kept.

Two deterministic sample-level exclusion rules are then applied in
ascending Mostrevisions rank order on the per-revision identity key
(timestamp, size); values inside kept samples are never edited:
repeated_import drops a page whose fraction of equal consecutive keys
exceeds 0.05 (history imported several times); copied_history drops a page
if >= 20% of its distinct keys already occur in earlier kept pages
(imported / copied history). Every dropped page is recorded in
filtered/<id>/build_stats.json.
"""
import array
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

    parsed = []
    for rank, pageid, value, title in sorted(pages):
        path = os.path.join(hist_dir, f"{pageid}.jsonl")
        vals = array.array("I")
        keys = []
        no_size = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if "error" in d:
                    raise SystemExit(f"{path}: error response")
                (p,) = d["query"]["pages"]
                if p["pageid"] != pageid or p["ns"] != 0:
                    raise SystemExit(f"{path}: wrong page block")
                for r in p["revisions"]:
                    sz = r.get("size")
                    if sz is None:
                        no_size += 1
                        continue
                    if type(sz) is not int or not 0 <= sz <= common.MAX_SIZE_BYTES:
                        raise SystemExit(f"{path}: implausible size {sz!r}")
                    vals.append(sz)
                    keys.append((r.get("timestamp"), sz))
        n = len(vals)
        if n < common.MIN_VALUES_PER_PAGE:
            raise SystemExit(f"page {pageid}: {n} values < {common.MIN_VALUES_PER_PAGE}")
        eq_key = sum(1 for i in range(1, n) if keys[i] == keys[i - 1] and keys[i][0] is not None)
        parsed.append((rank, pageid, value, title, vals, keys, no_size, eq_key))

    dropped = []
    kept = []
    union = set()
    owner = {}  # key -> list of kept ranks containing it
    rank_to_pageid = {}
    for rank, pageid, value, title, vals, keys, no_size, eq_key in parsed:
        n = len(vals)
        eq_frac = eq_key / n
        if eq_frac > common.MAX_EQUAL_CONSECUTIVE_KEY_FRAC:
            dropped.append({"rank": rank, "pageid": pageid, "title": title,
                            "rule": "repeated_import", "values": n,
                            "equal_consecutive_keys": eq_key, "eq_fraction": round(eq_frac, 6)})
            continue
        s = {k for k in keys if k[0] is not None}
        inter = s & union
        overlap = len(inter) / len(s)
        if overlap >= common.MAX_COPIED_OVERLAP_FRAC:
            cnt = collections.Counter()
            for k in inter:
                cnt.update(owner[k])
            best_rank, best_n = min(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
            dropped.append({"rank": rank, "pageid": pageid, "title": title,
                            "rule": "copied_history", "values": n,
                            "distinct_keys": len(s), "overlap_fraction": round(overlap, 6),
                            "max_overlap_kept_rank": best_rank,
                            "max_overlap_kept_pageid": rank_to_pageid[best_rank],
                            "max_overlap_kept_shared_keys": best_n})
            continue
        union |= s
        for k in s:
            owner.setdefault(k, []).append(rank)
        kept.append((rank, pageid, value, title, vals, keys, no_size, eq_key, overlap))
        rank_to_pageid[rank] = pageid
    del owner, union

    rows = []
    stats = {"pinned_pages": len(parsed), "pages": 0, "values": 0,
             "revisions_without_size": 0, "zero_size_values": 0,
             "rules": {"repeated_import": f"drop if equal consecutive (timestamp,size) keys / n > {common.MAX_EQUAL_CONSECUTIVE_KEY_FRAC}",
                       "copied_history": f"in rank order, drop if |set(keys) & union(kept)|/|set(keys)| >= {common.MAX_COPIED_OVERLAP_FRAC}"},
             "dropped_counts": {"repeated_import": sum(d["rule"] == "repeated_import" for d in dropped),
                                "copied_history": sum(d["rule"] == "copied_history" for d in dropped)},
             "dropped": dropped, "per_page": []}
    for rank, pageid, value, title, vals, keys, no_size, eq_key, overlap in kept:
        n = len(vals)
        blob = vals.tobytes()
        name = f"r{rank:04d}_p{pageid}.bin"
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(blob)
        mode_count = collections.Counter(vals).most_common(1)[0][1]
        zeros = vals.count(0)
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
            "min": min(vals),
            "max": max(vals),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "source_pageid": pageid,
            "source_title": title,
            "mostrevisions_rank": rank,
            "mostrevisions_value": value,
            "revisions_without_size": no_size,
        })
        stats["pages"] += 1
        stats["values"] += n
        stats["revisions_without_size"] += no_size
        stats["zero_size_values"] += zeros
        stats["per_page"].append({"rank": rank, "pageid": pageid, "values": n, "without_size": no_size,
                                  "zero_size": zeros, "mode_share": round(mode_count / n, 6),
                                  "equal_consecutive_keys": eq_key, "overlap_fraction": round(overlap, 6)})
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    stats["median_values"] = vc[len(vc) // 2]
    stats["max_mode_share"] = max(p["mode_share"] for p in stats["per_page"])
    stats["max_value"] = max(r["max"] for r in rows)
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print(f"pinned={stats['pinned_pages']} dropped={stats['dropped_counts']} "
          f"samples={stats['pages']} values={stats['values']} bytes={stats['total_bytes']} "
          f"median_values={stats['median_values']} without_size={stats['revisions_without_size']} "
          f"zero_size={stats['zero_size_values']} max_mode_share={stats['max_mode_share']} "
          f"max_value={stats['max_value']}")


if __name__ == "__main__":
    main()
