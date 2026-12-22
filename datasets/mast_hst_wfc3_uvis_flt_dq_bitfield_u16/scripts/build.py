#!/usr/bin/env python3
"""Decode the local DQ range pieces into raw little-endian uint16 chip images (local files only).

  build.py --data-dir <DATA_ROOT> --recipe-dir <RECIPE_DIR>

For every row of sources.tsv: re-run the full payload check (header SHA-256, HDU walk against the
pinned offsets, primary pins, DQ semantics), require the DQ SHA-256s to equal the ones recorded
by download.sh in download_plan.tsv (and the frozen pins in sources.tsv when present), then write
DQ,1 (EXT 3, CCDCHIP 2) and DQ,2 (EXT 6, CCDCHIP 1) as two separate samples
<rootname>_ccdchip<N>.u16 and one samples.jsonl row each.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_payload as cp  # noqa: E402
import hst_dq as hd  # noqa: E402

EXPECTED_FILES = 24


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    sources_path = recipe / "sources.tsv"
    sources = hd.read_sources(sources_path)
    dl = data / "downloads" / hd.DATASET_ID
    plan_path = dl / "download_plan.tsv"
    with plan_path.open(encoding="utf-8", newline="") as handle:
        plan = {r["filename"]: r for r in csv.DictReader(handle, delimiter="\t")}
    if len(sources) != EXPECTED_FILES or set(plan) != {r["filename"] for r in sources}:
        raise SystemExit("sources.tsv / download_plan.tsv selection mismatch")
    cal_vers = {r["cal_ver"] for r in sources}
    if len(cal_vers) != 1:
        raise SystemExit(f"more than one CAL_VER in the selection: {cal_vers}")

    out_dir = data / "samples" / hd.DATASET_ID / hd.SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u16"):
        stale.unlink()
    index_dir = data / "index" / hd.DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = data / "filtered" / hd.DATASET_ID
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    seen: dict[str, str] = {}
    for src in sorted(sources, key=lambda r: (int(r["year"]), r["filename"])):
        fn = src["filename"]
        pdir = dl / "pieces" / fn[:-len(".fits")]
        pieces = cp.load_pieces(pdir, src)
        if cp.header_digest(pieces, src) != src["headers_sha256"]:
            raise SystemExit(f"{fn}: header SHA-256 differs from the pin")
        layout = cp.check_layout(pieces, src)
        p = plan[fn]
        if p["version_id"] != src["version_id"] or p["etag"] != src["etag"]:
            raise SystemExit(f"{fn}: download_plan version/etag differ from sources.tsv")
        dq_hdus = [h for h in layout["hdus"] if h["name"] == "DQ"]
        for name, hdu, ext_index in (("dq1", dq_hdus[0], 3), ("dq2", dq_hdus[1], 6)):
            hlen = int(src[f"{name}_data_offset"]) - int(src[f"{name}_header_offset"])
            raw = pieces[name][hlen:]
            digest = hashlib.sha256(raw).hexdigest()
            if digest != p[f"{name}_sha256"]:
                raise SystemExit(f"{fn}: {name} SHA-256 differs from download_plan.tsv")
            if src.get(f"{name}_sha256") and digest != src[f"{name}_sha256"]:
                raise SystemExit(f"{fn}: {name} SHA-256 differs from the frozen pin in sources.tsv")
            words = cp.decode_chip(raw)
            stats = hd.dq_stats(words)
            hd.dq_semantics(stats)
            le = words.tobytes() if sys.byteorder == "little" else hd.decode_dq_le(raw)
            sample_sha = hashlib.sha256(le).hexdigest()
            if sample_sha in seen:
                raise SystemExit(f"{fn} {name}: duplicate of {seen[sample_sha]}")
            chip = hdu["chip"]
            rel = f"samples/{hd.DATASET_ID}/{hd.SERIES_ID}/{fn[:9]}_ccdchip{chip}.u16"
            seen[sample_sha] = rel
            (data / rel).write_bytes(le)
            rows.append({
                "dataset_id": hd.DATASET_ID, "series_id": hd.SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(le), "value_count": stats["n"],
                "sample_shape": [hd.NAXIS2, hd.NAXIS1],
                "source_file": fn, "source_url": src["url"], "fits_extension": ext_index,
                "extname": "DQ", "extver": hdu["extver"], "ccdchip": chip,
                "year": int(src["year"]), "association": src["association"],
                "proposal": src["proposal"], "filter": src["filter"], "aperture": src["aperture"],
                "exptime": float(src["exptime"]), "date_obs": src["date_obs"],
                "cal_ver": src["cal_ver"], "bpixtab": src["bpixtab"],
                "dq_data_sha256": digest, "sample_sha256": sample_sha,
                "minimum": stats["minimum"], "maximum": stats["maximum"],
                "zero_count": stats["zero_count"],
                "zero_fraction": round(stats["zero_count"] / stats["n"], 6),
                "distinct_values": stats["distinct"],
                "bit_counts": {str(k): v for k, v in stats["bit_counts"].items() if v},
                "top_codes": [[c, n] for c, n in stats["top_codes"]],
            })
            print(f"sample {rel} zero={stats['zero_count'] / stats['n']:.4f} distinct={stats['distinct']} "
                  f"max={stats['maximum']} cr4096={stats['bit_counts'][4096]}", flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    zf = sorted(r["zero_fraction"] for r in rows)
    summary = {"samples": len(rows), "total_bytes": total, "files": len(sources),
               "cal_ver": cal_vers.pop(), "zero_fraction_min": zf[0],
               "zero_fraction_median": zf[len(zf) // 2], "zero_fraction_max": zf[-1],
               "distinct_values_min": min(r["distinct_values"] for r in rows),
               "distinct_values_max": max(r["distinct_values"] for r in rows)}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print("build_summary", json.dumps(summary))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except hd.DQError as exc:
        raise SystemExit(f"build failed: {exc}")
