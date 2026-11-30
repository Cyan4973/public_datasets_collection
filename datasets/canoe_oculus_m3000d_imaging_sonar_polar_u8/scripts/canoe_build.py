#!/usr/bin/env python3
"""Build-side tool for the CANOE Oculus M3000d sonar recipe.

Subcommands:
  check-download DOWNLOAD_DIR  validate every pinned PNG (size, MD5, signature,
                               IHDR 512x380 / 8-bit / grey / no interlace);
                               invalid files are deleted, exit 1 if any.
  build DATA_ROOT              decode every pinned PNG, check the bearing rows,
                               emit rows 2..379 as one raw uint8 sample per
                               frame, write the sample index and ingest stats.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_common as cc  # noqa: E402
import canoe_png as png  # noqa: E402


def md5_file(p: Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_download(download_dir: Path) -> int:
    pins = cc.load_pins()
    bad = 0
    missing = 0
    total = 0
    for pin in pins:
        p = cc.local_png(download_dir, pin)
        if not p.exists():
            missing += 1
            print(f"missing {p}")
            continue
        data = p.read_bytes()
        reason = None
        if len(data) != pin["size_bytes"]:
            reason = f"size {len(data)} != {pin['size_bytes']}"
        elif hashlib.md5(data).hexdigest() != pin["md5"]:
            reason = "md5 mismatch"
        else:
            try:
                ihdr = png.read_ihdr(data)
            except png.PngError as e:
                reason = f"not a PNG: {e}"
            else:
                if ihdr != (cc.FRAME_WIDTH, cc.FRAME_HEIGHT, 8, 0, 0, 0, 0):
                    reason = f"IHDR {ihdr} != (512, 380, 8, 0, 0, 0, 0)"
        if reason:
            bad += 1
            print(f"INVALID {p}: {reason}; removed")
            p.unlink()
        else:
            total += len(data)
    print(f"check_download frames={len(pins)} valid={len(pins) - bad - missing} invalid={bad} missing={missing} bytes={total}")
    return 1 if (bad or missing) else 0


def frame_stats(payload: bytes) -> dict:
    hist = [0] * 256
    for v in payload:  # bytes iteration is fast enough for 567 x 193,536
        hist[v] += 1
    n = len(payload)
    present = [i for i in range(256) if hist[i]]
    modal = max(range(256), key=lambda i: hist[i])
    return {
        "hist": hist,
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "modal_value": modal,
        "modal_fraction": round(hist[modal] / n, 6),
        "zero_fraction": round(hist[0] / n, 6),
        "saturated_fraction": round((hist[254] + hist[255]) / n, 6),
        "mean": round(sum(i * c for i, c in enumerate(hist)) / n, 4),
    }


def build(data_root: Path) -> int:
    pins = cc.load_pins()
    download_dir = data_root / "downloads" / cc.DATASET_ID
    out_dir = data_root / "samples" / cc.DATASET_ID / cc.SERIES_ID
    index_dir = data_root / "index" / cc.DATASET_ID
    filtered_dir = data_root / "filtered" / cc.DATASET_ID
    tmp_dir = out_dir.with_name(out_dir.name + ".tmp")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    skipped = []
    seen_payload: dict[str, str] = {}
    union_hist = [0] * 256
    per_seq: dict[str, dict] = {}
    for i, pin in enumerate(pins):
        p = cc.local_png(download_dir, pin)
        if not p.exists():
            raise SystemExit(f"FATAL: missing {p}; run download.sh first")
        data = p.read_bytes()
        if len(data) != pin["size_bytes"] or hashlib.md5(data).hexdigest() != pin["md5"]:
            raise SystemExit(f"FATAL: {p} does not match its pinned size/MD5")
        w, h, pixels = png.decode_gray8(data, cc.FRAME_WIDTH, cc.FRAME_HEIGHT)
        bearings, payload = png.split_frame(pixels)
        table_sha = hashlib.sha256(struct.pack("<512h", *bearings)).hexdigest()
        if table_sha != cc.BEARING_TABLE_SHA256 or bearings[0] != cc.BEARING_FIRST or bearings[-1] != cc.BEARING_LAST:
            raise SystemExit(f"FATAL: {p} bearing table differs from the pinned 130-degree table "
                             f"(first={bearings[0]} last={bearings[-1]} sha256={table_sha}); configuration changed")
        if len(payload) != cc.SAMPLE_VALUES:
            raise SystemExit(f"FATAL: {p} payload has {len(payload)} values")
        st = frame_stats(payload)
        if st["distinct_values"] < cc.MIN_DISTINCT or st["modal_fraction"] > cc.MAX_MODAL_FRACTION:
            skipped.append({"key": pin["key"], "distinct_values": st["distinct_values"],
                            "modal_value": st["modal_value"], "modal_fraction": st["modal_fraction"]})
            print(f"skip degenerate {pin['key']} distinct={st['distinct_values']} modal_fraction={st['modal_fraction']}")
            continue
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payload:
            raise SystemExit(f"FATAL: {pin['key']} payload duplicates {seen_payload[digest]}")
        seen_payload[digest] = pin["key"]
        name = cc.sample_name(pin)
        (tmp_dir / name).write_bytes(payload)
        for v in range(256):
            union_hist[v] += st["hist"][v]
        s = per_seq.setdefault(pin["sequence"], {"frames": 0, "zero": 0.0, "sat": 0.0, "mean": 0.0,
                                                  "sat_max": 0.0, "zero_max": 0.0})
        s["frames"] += 1
        s["zero"] += st["zero_fraction"]
        s["sat"] += st["saturated_fraction"]
        s["mean"] += st["mean"]
        s["sat_max"] = max(s["sat_max"], st["saturated_fraction"])
        s["zero_max"] = max(s["zero_max"], st["zero_fraction"])
        rows.append({
            "dataset_id": cc.DATASET_ID,
            "series_id": cc.SERIES_ID,
            "sample_path": f"samples/{cc.DATASET_ID}/{cc.SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "sample_shape": [cc.RANGE_BINS, cc.FRAME_WIDTH],
            "sample_axes": ["range_bin", "beam"],
            "sequence": pin["sequence"],
            "source_key": pin["key"],
            "source_url": cc.BUCKET_URL + pin["key"],
            "source_md5": pin["md5"],
            "timestamp_us": pin["timestamp_us"],
            "min": st["min"],
            "max": st["max"],
            "mean": st["mean"],
            "distinct_values": st["distinct_values"],
            "modal_value": st["modal_value"],
            "modal_fraction": st["modal_fraction"],
            "zero_fraction": st["zero_fraction"],
            "saturated_fraction": st["saturated_fraction"],
            "sha256": digest,
        })
        if (i + 1) % 50 == 0:
            print(f"decoded {i + 1}/{len(pins)}")

    if len(skipped) > cc.MAX_SKIP_FRACTION * len(pins):
        raise SystemExit(f"FATAL: {len(skipped)} degenerate frames exceed {cc.MAX_SKIP_FRACTION:.0%} of {len(pins)}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.rename(out_dir)
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    seq_summary = {
        k: {"frames": v["frames"],
            "mean_zero_fraction": round(v["zero"] / v["frames"], 4),
            "max_zero_fraction": round(v["zero_max"], 4),
            "mean_saturated_fraction": round(v["sat"] / v["frames"], 4),
            "max_saturated_fraction": round(v["sat_max"], 4),
            "mean_value": round(v["mean"] / v["frames"], 2)}
        for k, v in sorted(per_seq.items())
    }
    stats = {
        "dataset_id": cc.DATASET_ID,
        "series_id": cc.SERIES_ID,
        "pinned_frames": len(pins),
        "emitted_samples": len(rows),
        "skipped_degenerate": skipped,
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "codes_present": [v for v in range(256) if union_hist[v]],
        "per_sequence": seq_summary,
        "aggregate_sha256": hashlib.sha256("".join(f"{Path(r['sample_path']).name}\t{r['sha256']}\n" for r in rows).encode()).hexdigest(),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "codes_present"}, indent=1))
    print(f"codes_present={len(stats['codes_present'])}")
    print(f"build samples={len(rows)} skipped={len(skipped)} bytes={stats['total_bytes']}")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("check-download", "build"):
        print(__doc__)
        return 2
    if sys.argv[1] == "check-download":
        return check_download(Path(sys.argv[2]))
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    sys.exit(main())
