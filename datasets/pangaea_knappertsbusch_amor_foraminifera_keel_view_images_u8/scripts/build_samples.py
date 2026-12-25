#!/usr/bin/env python3
"""Build: emit one raw uint8 sample per AMOR keel-view specimen TIFF (local files only).

Usage: build_samples.py <DATA_ROOT> <selection.tsv>

Order: selection.tsv order (table order), then TIFF members sorted by base name.
Kept: TIFFs whose base name follows the AMOR 15-character convention of Contents.htm and starts
with the slide stem (hand-edited derivatives such as '...keelpainted.tif' are excluded), written by
the AMOR camera software (Software tag 'National Instruments IMAQ'), and whose 640x480 strip raster is not constant and not a byte-identical repeat of an earlier kept
frame. Excluded frames are listed in filtered/<id>/ingest_stats.json with the reason.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import amor  # noqa: E402

DATASET_ID = "pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8"
SERIES_ID = "amor_keel_view_grey_u8"
POSITION_RE = re.compile(r"^Position (\d+):\t([^\t]*)\t([^\t]*)\t*([0-9.]*)")


def log_positions(text: str) -> dict[int, dict]:
    out = {}
    for line in text.splitlines():
        m = POSITION_RE.match(line)
        if m:
            status = m.group(2).strip() + ("/" + m.group(3).strip() if m.group(3).strip() else "")
            out[int(m.group(1))] = {"status": status, "zoom": m.group(4) or None}
    return out


def main() -> int:
    data_root, selection = Path(sys.argv[1]), Path(sys.argv[2])
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for path in (out_dir, index_dir, filtered_dir):
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True)

    rows = []
    excluded = []
    seen: dict[str, str] = {}
    per_slide = []
    total_bytes = 0
    for pin in amor.read_selection(selection):
        zpath = downloads / pin["zip_name"]
        tifs, _foreign = amor.check_zip(zpath, pin)
        kept_here = 0
        with zipfile.ZipFile(zpath) as zf:
            log_names = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == "log.txt"]
            positions = log_positions(zf.read(log_names[0]).decode("latin-1")) if log_names else {}
            for member in sorted(tifs, key=lambda n: n.rsplit("/", 1)[-1]):
                base = member.rsplit("/", 1)[-1][:-4]
                raster, reason = amor.amor_raster(zf.read(member))
                name_reason = amor.name_reason(member, pin["zip_name"])
                if name_reason:
                    raster, reason = None, name_reason
                if raster is not None:
                    lo, hi = min(raster), max(raster)
                    digest = hashlib.sha256(raster).hexdigest()
                    if lo == hi:
                        raster, reason = None, f"constant:{lo}"
                    elif digest in seen:
                        raster, reason = None, f"duplicate_of:{seen[digest]}"
                if raster is None:
                    excluded.append({"slide_zip": pin["zip_name"], "member": member, "reason": reason})
                    continue
                seen[digest] = base
                sample_path = out_dir / f"{base}.bin"
                if sample_path.exists():
                    raise SystemExit(f"duplicate sample name {base}")
                sample_path.write_bytes(raster)
                pos = int(base[-4:-2]) if base[-4:].isdigit() else None
                log = positions.get(pos, {})
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(sample_path.relative_to(data_root)),
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(raster),
                    "value_count": len(raster),
                    "shape": [amor.HEIGHT, amor.WIDTH],
                    "axes": ["image_row", "image_col"],
                    "min": lo,
                    "max": hi,
                    "zero_fraction": round(raster.count(0) / len(raster), 6),
                    "sha256": digest,
                    "event": pin["event"],
                    "sample_label": pin["sample_label"],
                    "slide": pin["slide"],
                    "slide_zip": pin["zip_name"],
                    "source_member": member,
                    "amor_position": pos,
                    "amor_log_status": log.get("status", "no log line"),
                    "amor_zoom": log.get("zoom"),
                })
                kept_here += 1
                total_bytes += len(raster)
        per_slide.append({"slide_zip": pin["zip_name"], "event": pin["event"], "tif_members": len(tifs), "kept": kept_here})

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "slides": len(per_slide),
        "tif_members": sum(s["tif_members"] for s in per_slide),
        "samples": len(rows),
        "total_bytes": total_bytes,
        "excluded": excluded,
        "per_slide": per_slide,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"samples={len(rows)} bytes={total_bytes} excluded={len(excluded)}")
    for item in excluded:
        print(f"  excluded {item['member']}: {item['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
