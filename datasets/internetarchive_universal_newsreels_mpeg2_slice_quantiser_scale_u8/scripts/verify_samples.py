#!/usr/bin/env python3
"""Independent verification: re-extract every file with verify_reader.py,
re-apply the profile and fill rules, and compare with the built samples,
the index and the manifest."""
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
import verify_reader as v  # noqa: E402

DATASET_ID = "internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8"
SERIES_ID = "mpeg2_slice_quantiser_scale_u8"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")
FILL_LIMIT = 0.8


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def check(args: tuple) -> dict:
    src, data_root, files_dir = args
    ident, fn, md5 = src[0], src[1], src[3]
    raw = (Path(files_dir) / ident / fn).read_bytes()
    if hashlib.md5(raw).hexdigest() != md5:
        return {"ident": ident, "error": "source md5 mismatch"}
    try:
        vals, info = v.extract(raw)
    except (v.VerifyError, IndexError, ValueError) as exc:
        return {"ident": ident, "error": str(exc)}
    if info["seq"] != {(720, 480, 2, 4)} or info["seq_ext"] != {(0x48, 0, 1, 0, 0)} or info["structures"] != {3}:
        return {"ident": ident, "error": f"profile {info['seq']} {info['seq_ext']} {info['structures']}"}
    if len(vals) != 30 * info["pictures"]:
        return {"ident": ident, "error": "slice count != 30 x pictures"}
    counts = collections.Counter(vals)
    fill = counts.most_common(1)[0][1] / len(vals)
    if fill >= FILL_LIMIT:
        return {"ident": ident, "excluded": True}
    name = f"samples/{DATASET_ID}/{SERIES_ID}/{ident}.u8"
    path = Path(data_root) / name
    if not path.is_file():
        return {"ident": ident, "error": "sample missing"}
    sample = path.read_bytes()
    if sample != vals:
        return {"ident": ident, "error": "bytes differ from independent re-extraction"}
    if len(counts) < 8:
        return {"ident": ident, "error": f"only {len(counts)} distinct values"}
    if len(sample) < 1000:
        return {"ident": ident, "error": "fewer than 1000 values"}
    return {"ident": ident, "name": name, "n": len(sample), "sha256": hashlib.sha256(sample).hexdigest(),
            "min": min(sample), "max": max(sample)}


def main() -> int:
    recipe_dir, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    s = series[0]
    sources = [l.split("\t") for l in (recipe_dir / "sources.tsv").read_text().splitlines()[1:] if l]
    files_dir = data_root / "downloads" / DATASET_ID / "files"
    with concurrent.futures.ProcessPoolExecutor(jobs) as pool:
        res = list(pool.map(check, [(r, str(data_root), str(files_dir)) for r in sources], chunksize=1))
    errors = [f"{r['ident']}: {r['error']}" for r in res if "error" in r]
    if errors:
        fail(f"{len(errors)} files failed, first: " + "; ".join(errors[:5]))
    kept = {r["name"]: r for r in res if "name" in r}
    excluded = sorted(r["ident"] for r in res if r.get("excluded"))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l]
    seen = set()
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index row type fields wrong: {r['sample_path']}")
        k = kept.get(r["sample_path"])
        if k is None or r["sample_path"] in seen:
            fail(f"unexpected or duplicate index row {r['sample_path']}")
        seen.add(r["sample_path"])
        if (r["value_count"], r["sample_size_bytes"], r["sha256"], r["min"], r["max"]) != (k["n"], k["n"], k["sha256"], k["min"], k["max"]):
            fail(f"index fields disagree with re-extraction: {r['sample_path']}")
    if seen != set(kept):
        fail(f"index rows {len(seen)} != independently kept files {len(kept)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk ^ seen)} files not matching the index")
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
    print(json.dumps({"verify": "ok", "samples": len(rows), "excluded_fill": excluded, "total_values": total,
                      "median_values": statistics.median(sizes), "min_values": min(sizes), "max_values": max(sizes),
                      "global_min": min(r["min"] for r in rows), "global_max": max(r["max"] for r in rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
