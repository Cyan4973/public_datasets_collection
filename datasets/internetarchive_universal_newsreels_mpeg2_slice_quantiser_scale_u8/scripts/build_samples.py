#!/usr/bin/env python3
"""Decode every pinned newsreel MPEG-2 program stream and emit its per-slice
quantiser_scale sequence (decode order) as one raw uint8 sample per file.

Fatal (whole build fails): size/MD5 mismatch, any program-stream or
elementary-stream format error (lost sync, truncated packet, slice outside a
picture, quantiser_scale_code 0, a picture whose slices are not rows 1..30
once each in order, missing picture coding extension), or a file whose
sequence parameters leave the pinned profile.

Documented exclusion (not fatal, recorded in build_stats.json): a file whose
most frequent quantiser_scale value fills >= 80 % of its slices (encoder held
a near-constant quantiser). verify_samples.py applies the same rule.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpeg2_slices as m  # noqa: E402

DATASET_ID = "internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8"
SERIES_ID = "mpeg2_slice_quantiser_scale_u8"
FILL_LIMIT = 0.8
MIN_VALUES = 1000


def sample_name(ident: str) -> str:
    return f"{ident}.u8"


def process(args: tuple) -> dict:
    row, files_dir = args
    ident, fn, size, md5 = row[0], row[1], int(row[2]), row[3]
    data = (Path(files_dir) / ident / fn).read_bytes()
    if len(data) != size:
        raise SystemExit(f"{ident}: size {len(data)} != pinned {size}")
    if hashlib.md5(data).hexdigest() != md5:
        raise SystemExit(f"{ident}: md5 mismatch")
    try:
        scales, st = m.decode_file(data)
    except m.FormatError as exc:
        raise SystemExit(f"{ident}: {exc}") from exc
    probs = m.profile_problems(st)
    if probs:
        raise SystemExit(f"{ident}: profile mismatch: {'; '.join(probs)}")
    if st["slices"] != st["pictures"] * m.EXPECTED_ROWS:
        raise SystemExit(f"{ident}: {st['slices']} slices for {st['pictures']} pictures")
    allowed = set(m.LINEAR[1:]) | set(m.NON_LINEAR[1:])
    if not set(scales) <= allowed:
        raise SystemExit(f"{ident}: value outside Table 7-6")
    counts = collections.Counter(scales)
    top_value, top_n = counts.most_common(1)[0]
    res = {
        "ident": ident, "fn": fn, "md5": md5, "row": row, "scales": bytes(scales),
        "fill": top_n / len(scales), "top_value": top_value, "stats": st,
    }
    return res


def main() -> int:
    sources, files_dir, samples_root, index_path, stats_path, jobs = sys.argv[1:7]
    rows = [line.split("\t") for line in Path(sources).read_text().splitlines()[1:] if line]
    out_dir = Path(samples_root) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    with concurrent.futures.ProcessPoolExecutor(int(jobs)) as pool:
        results = list(pool.map(process, [(r, files_dir) for r in rows], chunksize=1))
    index_rows, excluded = [], []
    for res in sorted(results, key=lambda r: r["ident"]):
        data, st, row = res["scales"], res["stats"], res["row"]
        if res["fill"] >= FILL_LIMIT:
            excluded.append({"identifier": res["ident"], "reason": f"value {res['top_value']} fills {res['fill']:.3f}"})
            continue
        if len(data) < MIN_VALUES or len(set(data)) < 8:
            raise SystemExit(f"{res['ident']}: degenerate output ({len(data)} values, {len(set(data))} distinct)")
        name = sample_name(res["ident"])
        (out_dir / name).write_bytes(data)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "min": min(data),
            "max": max(data),
            "distinct_values": len(set(data)),
            "top_value_fill": round(res["fill"], 6),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_identifier": res["ident"],
            "source_file": res["fn"],
            "source_md5": res["md5"],
            "release_year": row[4],
            "licenseurl": row[6],
            "pictures": st["pictures"],
            "picture_types": st["picture_types"],
            "pictures_by_q_scale_type": {str(k): v for k, v in st["q_scale_type"].items()},
            "slices_by_q_scale_type": {str(k): v for k, v in st["slices_by_q_scale_type"].items()},
            "duration_seconds": round(st["pictures"] * 1001 / 30000, 3),
        })
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in index_rows]
    agg = hashlib.sha256()
    for r in index_rows:
        agg.update(r["sha256"].encode())
    hist = collections.Counter()
    qst = collections.Counter()
    for res in results:
        if not any(e["identifier"] == res["ident"] for e in excluded):
            hist.update(res["scales"])
            qst.update({str(k): v for k, v in res["stats"]["slices_by_q_scale_type"].items()})
    stats = {
        "sources": len(rows),
        "sample_count": len(index_rows),
        "excluded_fill": excluded,
        "total_values": sum(sizes),
        "total_size_bytes": sum(sizes),
        "median_values": statistics.median(sizes),
        "min_values": min(sizes),
        "max_values": max(sizes),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "slices_by_q_scale_type": dict(qst),
        "value_histogram": {str(k): v for k, v in sorted(hist.items())},
        "years": len({r["release_year"] for r in index_rows}),
        "aggregate_sha256": agg.hexdigest(),
        "source_bytes": sum(int(r[2]) for r in rows),
    }
    Path(stats_path).parent.mkdir(parents=True, exist_ok=True)
    Path(stats_path).write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "value_histogram"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
