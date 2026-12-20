#!/usr/bin/env python3
"""Independent verification: re-extract global_gain with verify_side_info and compare."""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import statistics
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_side_info as v  # noqa: E402

DATASET_ID = "internetarchive_librivox_mp3_granule_global_gain_u8"
SERIES_ID = "mp3_granule_global_gain_u8"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def check(args: tuple) -> str:
    row, src, data_root, files_dir = args
    ident, fn, md5 = src[0], src[1], src[3]
    raw = (Path(files_dir) / ident / fn).read_bytes()
    if hashlib.md5(raw).hexdigest() != md5:
        return f"{ident}/{fn}: source md5 mismatch"
    try:
        gains, info = v.extract(raw)
    except (v.VerifyError, IndexError, ValueError) as exc:
        return f"{ident}/{fn}: {exc}"
    if info.get("encoder") != "LAME3.99r":
        return f"{ident}/{fn}: encoder {info.get('encoder')}"
    if info.get("frames") != len(gains) or info.get("bytes") != info["audio_bytes"]:
        return f"{ident}/{fn}: Info frame/byte counts disagree with stream"
    sample = (Path(data_root) / row["sample_path"]).read_bytes()
    if sample != gains:
        return f"{row['sample_path']}: bytes differ from independent re-extraction"
    if len(sample) != row["value_count"] or len(sample) != row["sample_size_bytes"]:
        return f"{row['sample_path']}: size fields wrong"
    if hashlib.sha256(sample).hexdigest() != row["sha256"]:
        return f"{row['sample_path']}: sha256"
    if min(sample) != row["min"] or max(sample) != row["max"]:
        return f"{row['sample_path']}: min/max"
    counts = collections.Counter(sample)
    if len(counts) < 8:
        return f"{row['sample_path']}: only {len(counts)} distinct values"
    if counts.most_common(1)[0][1] / len(sample) >= 0.8:
        return f"{row['sample_path']}: one value fills >= 80%"
    if len(sample) < 1000:
        return f"{row['sample_path']}: fewer than 1000 values"
    return ""


def main() -> int:
    recipe_dir, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    s = series[0]
    sources = [l.split("\t") for l in (recipe_dir / "sources.tsv").read_text().splitlines()[1:] if l]
    by_name = {f"samples/{DATASET_ID}/{SERIES_ID}/{r[0]}__{r[1][:-4]}.u8": r for r in sources}
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources.tsv has {len(sources)}")
    seen = set()
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index row type fields wrong: {r['sample_path']}")
        if r["sample_path"] not in by_name or r["sample_path"] in seen:
            fail(f"unexpected or duplicate sample {r['sample_path']}")
        seen.add(r["sample_path"])
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk ^ seen)} files not matching the index")
    files_dir = data_root / "downloads" / DATASET_ID / "files"
    with concurrent.futures.ProcessPoolExecutor(jobs) as pool:
        errors = [e for e in pool.map(check, [(r, by_name[r["sample_path"]], str(data_root), str(files_dir)) for r in rows], chunksize=2) if e]
    if errors:
        fail(f"{len(errors)} samples failed, first: " + "; ".join(errors[:5]))
    sizes = [r["value_count"] for r in rows]
    total = sum(sizes)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if total < 10000 or statistics.median(sizes) < 1000:
        fail("acceptance floors not met")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample payloads")
    print(json.dumps({"verify": "ok", "samples": len(rows), "total_values": total,
                      "median_values": statistics.median(sizes), "min_values": min(sizes), "max_values": max(sizes),
                      "global_min": min(r["min"] for r in rows), "global_max": max(r["max"] for r in rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
