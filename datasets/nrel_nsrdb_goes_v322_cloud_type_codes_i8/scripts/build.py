#!/usr/bin/env python3
"""Build int8 cloud-type site-year samples from the local range cache only.

Usage: build.py <data_root>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import nsrdb_ct as N  # noqa: E402

DATASET_ID = "nrel_nsrdb_goes_v322_cloud_type_codes_i8"
SERIES_ID = "cloud_type_i8"
CHUNK_LIST_SHA256 = "e04a8f80d9fbfaa0822fe3c4d3ec6f8c2f184edc1653689df758032b31f88d6a"


def main():
    root = Path(sys.argv[1])
    cfg = N.REAL
    store_dir = root / "downloads" / DATASET_ID / "ranges"
    store = H.RangeStore(store_dir, cfg["size"])
    try:
        plan = N.resolve(store, cfg)
    except H.Need as need:
        raise SystemExit(f"download incomplete: {len(need.ranges)} ranges missing; run download.sh")
    if plan["chunk_list_sha256"] != CHUNK_LIST_SHA256:
        raise SystemExit(f"chunk list sha256 {plan['chunk_list_sha256']} != pinned")
    counts, tail = N.check_chunks(store, cfg, plan)
    sites_meta = plan["sites"]

    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    rows, excluded = [], []
    sites = ["gid\tlatitude\tlongitude\televation_m\tcountry\tsite_chunk_column\toffset_in_chunk\tna_fraction\tdistinct_codes\tstatus"]
    tot_vals = tot_na = 0
    out_counts = {v: 0 for v in N.VALID_CODES}
    max_mode = 0.0
    seen = {}  # sha256 of a kept series -> gid
    kept_in_col = {}  # column -> [(gid, series)] kept so far
    for gid, c, s, vals in N.extract_sites(store, cfg, plan):
        lat, lon, elev, _tz, country = sites_meta[gid]
        keep, na, distinct = N.site_status(vals)
        line = f"{gid}\t{lat:.2f}\t{lon:.2f}\t{elev}\t{country}\t{c}\t{s}\t{na:.6f}\t{distinct}"
        digest = hashlib.sha256(vals).hexdigest()
        dup_of = seen.get(digest) if keep else None
        near = None
        if keep and dup_of is None:
            for g2, v2 in kept_in_col.get(c, []):
                if N.near_duplicate(vals, v2):
                    near = (g2, N.same_steps(vals, v2) / len(vals))
                    break
        if not keep or dup_of is not None or near is not None:
            if dup_of is not None:
                reason = f"duplicate_of_{dup_of}"
            elif near is not None:
                reason = f"near_duplicate_of_{near[0]}_agreement_{near[1]:.4f}"
            else:
                reason = "constant" if distinct < 2 else "na_fraction_above_0.80"
            excluded.append({"gid": gid, "reason": reason, "na_fraction": round(na, 6),
                             "distinct_codes": distinct})
            sites.append(line + f"\texcluded:{reason}")
            continue
        seen[digest] = gid
        kept_in_col.setdefault(c, []).append((gid, vals))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/gid_{gid:07d}.bin"
        (root / rel).write_bytes(vals)
        codes = sorted({N.signed(b) for b in vals})
        mode = max(vals.count(b) for b in set(vals)) / len(vals)
        max_mode = max(max_mode, mode)
        for v in N.VALID_CODES:
            out_counts[v] += vals.count(v & 0xFF)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(vals),
            "value_count": len(vals),
            "nsrdb_gid": gid,
            "latitude": round(lat, 2),
            "longitude": round(lon, 2),
            "elevation_m": elev,
            "country": country,
            "site_chunk_column": c,
            "offset_in_chunk": s,
            "min": codes[0],
            "max": codes[-1],
            "distinct_codes": distinct,
            "na_fraction": round(na, 6),
            "mode_fraction": round(mode, 6),
        })
        sites.append(line + "\tkept")
        tot_vals += len(vals)
        tot_na += vals.count(N.NA_CODE & 0xFF)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "sites.tsv").write_text("\n".join(sites) + "\n")
    stats = {
        "samples": len(rows),
        "excluded_sites": excluded,
        "values": tot_vals,
        "bytes": tot_vals,
        "na_fraction": round(tot_na / max(1, tot_vals), 6),
        "max_site_mode_fraction": round(max_mode, 6),
        "code_fractions_kept": {str(k): round(v / max(1, tot_vals), 6) for k, v in out_counts.items()},
        "code_counts_all_selected_chunks": {str(k): v for k, v in counts.items()},
        "fill_tail_chunks": len(tail),
        "chunk_count": plan["chunk_count"],
        "chunk_list_sha256": plan["chunk_list_sha256"],
        "btree_leaf_count": plan["btree_leaf_count"],
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_sites"}),
          f"excluded={len(excluded)}")
    if not rows:
        raise SystemExit("no samples built")


if __name__ == "__main__":
    main()
