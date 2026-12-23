#!/usr/bin/env python3
"""Verify the built samples against the local MPEG-2 files.

For every pinned file: size and MD5, then an independent re-derivation with
verify_reader.py (separately written string-based decoder). The result must
equal the stored sample byte for byte (little-endian int16), or the file must
appear in build_stats.json's exclusions for the same reason class (profile /
fill). Files pinned in defective_sources.tsv must make the independent reader
fail with their pinned reader error and be excluded by the build as
"source defect: <pinned primary error>". Also checks: index rows <-> sample files <-> manifest sample_count and
total_size_bytes, value_count * 2 == file size, >= 1000 values and >= 64
distinct values per sample, values inside the f_code 7 range [-1024, 1023],
most frequent value < 80 %, no duplicate payloads, and the median floor.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import re
import statistics
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_reader as vr  # noqa: E402

DATASET_ID = "ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
SERIES_ID = "mpeg2_forward_motion_vector_horizontal_i16"
FILL_LIMIT = 0.8


def check(args: tuple) -> dict:
    row, files_dir, defect = args
    ident, fn, size, md5 = row[0], row[1], int(row[2]), row[3]
    data = (Path(files_dir) / ident / fn).read_bytes()
    if len(data) != size or hashlib.md5(data).hexdigest() != md5:
        return {"ident": ident, "error": "size/md5 mismatch"}
    try:
        vals = vr.decode(data)
    except vr.Broken as exc:
        if defect is not None and str(exc) == defect[2]:
            return {"ident": ident, "excluded": "defect", "detail": str(exc)}
        return {"ident": ident, "error": f"independent reader failed: Broken: {exc}"}
    except vr.Reject as exc:
        return {"ident": ident, "excluded": "profile", "detail": str(exc)}
    except (vr.Broken, IndexError, KeyError, ValueError, NameError, TypeError) as exc:
        return {"ident": ident, "error": f"independent reader failed: {type(exc).__name__}: {exc}"}
    if defect is not None:
        return {"ident": ident, "error": "pinned as defective but the independent reader decoded it"}
    if not vals:
        return {"ident": ident, "excluded": "profile", "detail": "no vectors"}
    top = collections.Counter(vals).most_common(1)[0][1] / len(vals)
    if top >= FILL_LIMIT:
        return {"ident": ident, "excluded": "fill"}
    return {"ident": ident, "payload": struct.pack(f"<{len(vals)}h", *vals), "n": len(vals),
            "distinct": len(set(vals)), "min": min(vals), "max": max(vals), "fill": top}


def manifest_counts(manifest: str) -> tuple[int, int]:
    block = manifest.split("[[series]]", 1)[1]
    sc = int(re.search(r"^sample_count\s*=\s*(\d+)", block, re.M).group(1))
    ts = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", block, re.M).group(1))
    return sc, ts


def main() -> int:
    recipe, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    rows = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines()[1:] if l]
    defects = {f[0]: f for f in (l.split("\t") for l in
               (recipe / "defective_sources.tsv").read_text().splitlines()[1:] if l)}
    files_dir = data_root / "downloads" / DATASET_ID / "files"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    by_ident = {r["source_identifier"]: r for r in index}
    excluded_build = {e["identifier"]: e["reason"] for e in stats["excluded"]}
    errors = []
    with concurrent.futures.ProcessPoolExecutor(jobs) as pool:
        results = list(pool.map(check, [(r, files_dir, defects.get(r[0])) for r in rows], chunksize=1))
    seen = {}
    for res in results:
        ident = res["ident"]
        if "error" in res:
            errors.append(f"{ident}: {res['error']}")
            continue
        if "excluded" in res:
            reason = excluded_build.get(ident, "")
            if res["excluded"] == "defect":
                want = "source defect: " + defects[ident][1]
                ok = reason == want
            else:
                want = "profile" if res["excluded"] == "profile" else "fills"
                ok = want in reason and not reason.startswith("source defect")
            if not ok:
                errors.append(f"{ident}: verify excludes ({res['excluded']}: {res.get('detail', '')}) but build says {reason!r}")
            if ident in by_ident:
                errors.append(f"{ident}: excluded by verify but present in index")
            continue
        r = by_ident.get(ident)
        if r is None:
            errors.append(f"{ident}: missing from index (build exclusion {excluded_build.get(ident)!r})")
            continue
        p = data_root / r["sample_path"]
        stored = p.read_bytes()
        if stored != res["payload"]:
            errors.append(f"{ident}: stored sample differs from independent re-derivation "
                          f"({len(stored) // 2} vs {res['n']} values)")
        if r["value_count"] != res["n"] or r["sample_size_bytes"] != len(stored) or len(stored) != 2 * res["n"]:
            errors.append(f"{ident}: index counts inconsistent")
        if (r["min"], r["max"]) != (res["min"], res["max"]) or not -1024 <= res["min"] <= res["max"] <= 1023:
            errors.append(f"{ident}: min/max {res['min']}..{res['max']} vs index {r['min']}..{r['max']}")
        if res["n"] < 1000 or res["distinct"] < 64:
            errors.append(f"{ident}: degenerate ({res['n']} values, {res['distinct']} distinct)")
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                        ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != want:
                errors.append(f"{ident}: index field {k}={r.get(k)!r}")
        sha = hashlib.sha256(stored).hexdigest()
        if sha in seen:
            errors.append(f"{ident}: duplicate payload of {seen[sha]}")
        seen[sha] = ident
    files_on_disk = {q.name for q in sample_dir.glob("*")}
    if files_on_disk != {Path(r["sample_path"]).name for r in index}:
        errors.append("sample directory does not match the index")
    sc, ts = manifest_counts((recipe / "manifest.toml").read_text())
    real_ts = sum(r["sample_size_bytes"] for r in index)
    if sc != len(index) or ts != real_ts:
        errors.append(f"manifest sample_count/total_size_bytes {sc}/{ts} != realized {len(index)}/{real_ts}")
    sizes = [r["value_count"] for r in index]
    if not index or statistics.median(sizes) < 1000 or sum(sizes) < 10000:
        errors.append("acceptance floor not met")
    if errors:
        print("VERIFY FAILED:\n  " + "\n  ".join(errors[:40]), file=sys.stderr)
        return 1
    print(json.dumps({"verify": "ok", "samples": len(index), "excluded": len(excluded_build),
                      "total_values": sum(sizes), "total_size_bytes": real_ts,
                      "median_values": statistics.median(sizes)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
