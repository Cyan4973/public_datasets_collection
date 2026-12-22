#!/usr/bin/env python3
"""Build MTBLS13213 1r samples from the locally fetched ZIP byte ranges.

Usage: build_samples.py DATA_ROOT RECIPE_DIR [--members TSV] [--ranges DIR]

For every row of members.tsv: re-validate range A / range B (local headers,
raw-DEFLATE termination, data descriptors, CRC32 and sizes against the pinned
central-directory values), re-apply the selection rule from procs/acqus,
decode <id>/pdata/1/1r as 65,536 little-endian int32 values and write them
unchanged to samples/<dataset>/urine_noesy_1r_i32/<id>.i32. NC_proc is kept as
index metadata only (physical intensity = value * 2**NC_proc, not applied).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mtbls_nmr as M  # noqa: E402

DATASET_ID = "metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32"
SERIES = "urine_noesy_1r_i32"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data_root")
    ap.add_argument("recipe_dir")
    ap.add_argument("--members", default="")
    ap.add_argument("--ranges", default="")
    args = ap.parse_args()
    root = Path(args.data_root)
    members = M.read_members(args.members or os.path.join(args.recipe_dir, "members.tsv"))
    ranges = Path(args.ranges or root / "downloads" / DATASET_ID / "ranges")
    out_dir = root / "samples" / DATASET_ID / SERIES
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    rows = []
    digests = set()
    nc_hist = collections.Counter()
    for sid in sorted(members, key=int):
        row = members[sid]
        try:
            a = (ranges / f"{sid}.a").read_bytes()
            b = (ranges / f"{sid}.b").read_bytes()
            r1, procs, acqus = M.decode_sample(a, b, row)
            v = M.param_verdict(procs, acqus)
            if not v["ok"]:
                raise M.Bad(f"selection rule failed: {v['reasons']}")
            st = M.r1_stats(r1)
        except M.ERRORS as exc:
            raise SystemExit(f"FATAL {sid}: {exc}")
        n = M.SI_EXPECTED
        vals = struct.unpack(f"<{n}i", r1)
        freq = collections.Counter(vals)
        top_value, top_count = freq.most_common(1)[0]
        if top_count > 0.25 * n:
            raise SystemExit(f"FATAL {sid}: value {top_value} fills {top_count / n:.3f} of the spectrum")
        payload = struct.pack(f"<{n}i", *vals)  # explicit little-endian re-encode (== r1 bytes)
        if payload != r1:
            raise SystemExit(f"FATAL {sid}: re-encode mismatch")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            raise SystemExit(f"FATAL {sid}: duplicate 1r payload")
        digests.add(digest)
        path = out_dir / f"{sid}.i32"
        path.write_bytes(payload)
        nc_hist[v["nc_proc"]] += 1
        big = sum(1 for x in vals if x >= 65536 or x < -65536)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_id": sid,
            "sample_path": str(path.relative_to(root)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "shape": [n],
            "nc_proc": v["nc_proc"],
            "scale_note": "physical intensity = value * 2**nc_proc (not applied)",
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "zero_fraction": round(freq.get(0, 0) / n, 6),
            "abs_ge_2p16_fraction": round(big / n, 6),
            "negative_fraction": round(sum(1 for x in vals if x < 0) / n, 6),
            "sha256": digest,
            "source_member": f"{sid}/pdata/1/1r",
            "source_crc32": row["r1_crc"],
        })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES,
        "samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "nc_proc_histogram": {str(k): c for k, c in sorted(nc_hist.items())},
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "median_abs_ge_2p16_fraction": sorted(r["abs_ge_2p16_fraction"] for r in rows)[len(rows) // 2],
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
