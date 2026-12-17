#!/usr/bin/env python3
"""Emit one raw uint8 512 x N image per pinned Viking Lander broadband high-res singlet."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vlcam  # noqa: E402

EXPECTED_SOURCES = 1323
NATURAL_RECORD_KIND = "viking_lander_facsimile_camera_image_event"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_dir = args.data_dir
    sources = vlcam.read_sources(args.recipe_dir / "sources.tsv")
    if len(sources) != EXPECTED_SOURCES:
        raise SystemExit(f"expected {EXPECTED_SOURCES} sources, found {len(sources)}")
    download_dir = data_dir / "downloads" / vlcam.DATASET_ID
    meta = download_dir / "meta"

    derived = []
    for lander in ("1", "2"):
        rows = vlcam.parse_catalog(meta / f"vl{lander}_catalog.csv")
        derived += [(r["lander"], r["file_name"]) for r in rows if vlcam.classify(r) == "keep"]
    if derived != [(s["lander"], s["file_name"]) for s in sources]:
        raise SystemExit("selection re-derived from local catalogs differs from sources.tsv")

    sample_root = data_dir / "samples" / vlcam.DATASET_ID
    series_dir = sample_root / vlcam.SERIES_ID
    index_dir = data_dir / "index" / vlcam.DATASET_ID
    filtered_dir = data_dir / "filtered" / vlcam.DATASET_ID
    for path in (sample_root, index_dir):
        if path.exists():
            shutil.rmtree(path)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    excluded = []
    hist_mismatch = []
    non4_total = 0
    seen = set()
    for s in sources:
        stem = s["file_name"][: -len(".img")]
        d = download_dir / "data_raw" / f"lander_{s['lander']}" / f"{stem[2]}xxx"
        raw = (d / f"{stem}.img").read_bytes()
        if len(raw) != int(s["img_size"]) or hashlib.md5(raw).hexdigest() != s["img_md5"]:
            raise SystemExit(f"{stem}.img size/MD5 differs from pin; re-run download.sh")
        xml = d / f"{stem}.xml"
        if hashlib.md5(xml.read_bytes()).hexdigest() != s["xml_md5"]:
            raise SystemExit(f"{stem}.xml MD5 differs from pin; re-run download.sh")
        label = vlcam.parse_label(xml)
        data, stats = vlcam.extract(raw, label, s)
        reason = vlcam.excluded_reason(stats)
        if reason:
            excluded.append({"product": stem, "reason": reason, **stats})
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            raise SystemExit(f"duplicate image payload {stem}")
        seen.add(digest)
        if not stats["histogram_match"]:
            hist_mismatch.append(stem)
        non4_total += stats["non_multiple_of_4"]
        out = series_dir / f"{stem}.u8"
        out.write_bytes(data)
        rows.append({
            "dataset_id": vlcam.DATASET_ID,
            "series_id": vlcam.SERIES_ID,
            "sample_path": str(out.relative_to(data_dir)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "sample_shape": [vlcam.LINES, stats["samples"]],
            "sample_axes": ["mirror_elevation_line", "azimuth_scan_sample"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_product": s["logical_identifier"],
            "lander": int(s["lander"]),
            "camera": int(s["camera"]),
            "diode": s["diode"],
            "start_time": s["start_time"],
            "sol_number": int(s["sol_number"]),
            "gain_number": label["gain_number"],
            "offset_number": label["offset_number"],
            "rescan_total_samples": label["rescan_total_samples"],
            "missing_scans": label["missing_scans"],
            "catalog_expected_samples": stats["catalog_expected_samples"],
            "zero_fraction": round(stats["zero_fraction"], 6),
            "dominant_fraction": round(stats["dominant_fraction"], 6),
            "distinct_values": stats["distinct_values"],
            "non_multiple_of_4": stats["non_multiple_of_4"],
            "histogram_match": stats["histogram_match"],
            "min": stats["min"],
            "max": stats["max"],
            "sha256": digest,
        })

    with open(index_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    sizes = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": vlcam.DATASET_ID,
        "pinned_products": len(sources),
        "emitted": len(rows),
        "excluded": excluded,
        "total_bytes": total,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "min_values": sizes[0] if sizes else 0,
        "max_values": sizes[-1] if sizes else 0,
        "non_multiple_of_4_values": non4_total,
        "histogram_mismatch_products": hist_mismatch,
        "products_with_zero_fraction_over_10pct": sum(1 for r in rows if r["zero_fraction"] > 0.10),
        "products_truncated_vs_catalog": sum(1 for r in rows if r["sample_shape"][1] != r["catalog_expected_samples"]),
        "by_lander_diode": {},
    }
    for r in rows:
        key = f"vl{r['lander']}_{r['diode']}"
        summary["by_lander_diode"][key] = summary["by_lander_diode"].get(key, 0) + 1
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"emitted={len(rows)} excluded={len(excluded)} total_bytes={total} median_values={summary['median_values']}"
          f" non_multiple_of_4={non4_total} histogram_mismatch={len(hist_mismatch)}")
    for e in excluded:
        print(f"excluded {e['product']} {e['reason']}")
    if not rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
