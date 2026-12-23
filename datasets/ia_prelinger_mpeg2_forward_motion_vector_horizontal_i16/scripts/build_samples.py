#!/usr/bin/env python3
"""Decode every pinned Prelinger MPEG-2 program stream and emit its forward
motion vector horizontal components (decode order) as one raw little-endian
int16 sample per film.

Fatal (whole build fails): size/MD5 mismatch, any program-stream or video
syntax error (lost sync, truncated packet, invalid VLC, a slice that does not
end bit-exact before the next start code, a picture not covered exactly once
by its slices, more than 64 coefficients in a block, ...).

Pinned source defects (defective_sources.tsv): a file listed there must fail
with exactly its pinned error message (damaged bytes in the archived file) and
is excluded; if it decodes, or fails differently, the build fails. A format
error in any other file is fatal.

Documented exclusions (not fatal, recorded in build_stats.json; verify applies
the same rules): a file with any sequence header, sequence extension or
picture coding extension outside the pinned encoder profile (ProfileError:
other size / bit rate / f_codes, field pictures, scalable extensions), and a
file whose most frequent emitted value fills >= 80 % of its values.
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
import mpeg2_mv as m  # noqa: E402

DATASET_ID = "ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
SERIES_ID = "mpeg2_forward_motion_vector_horizontal_i16"
FILL_LIMIT = 0.8
MIN_VALUES = 1000
MIN_DISTINCT = 64


def load_defects(path: Path) -> dict:
    out = {}
    for line in path.read_text().splitlines()[1:]:
        if line:
            f = line.split("\t")
            out[f[0]] = f[1]
    return out


def process(args: tuple) -> dict:
    row, files_dir, defects = args
    ident, fn, size, md5 = row[0], row[1], int(row[2]), row[3]
    data = (Path(files_dir) / ident / fn).read_bytes()
    if len(data) != size:
        raise SystemExit(f"{ident}: size {len(data)} != pinned {size}")
    if hashlib.md5(data).hexdigest() != md5:
        raise SystemExit(f"{ident}: md5 mismatch")
    try:
        vals, st = m.decode_file(data)
    except m.ProfileError as exc:
        return {"ident": ident, "excluded": f"profile: {exc}"}
    except (m.FormatError, IndexError) as exc:
        want = defects.get(ident)
        if want is not None and isinstance(exc, m.FormatError) and str(exc) == want:
            return {"ident": ident, "excluded": f"source defect: {exc}"}
        raise SystemExit(f"{ident}: format error: {exc}") from exc
    if ident in defects:
        raise SystemExit(f"{ident}: pinned as defective ({defects[ident]}) but decoded cleanly")
    probs = m.profile_problems(st)
    if probs:
        return {"ident": ident, "excluded": "profile: " + "; ".join(probs)}
    if sys.byteorder != "little":
        vals.byteswap()
    payload = vals.tobytes()
    if sys.byteorder != "little":
        vals.byteswap()
    counts = collections.Counter(vals)
    top_value, top_n = counts.most_common(1)[0] if vals else (None, 0)
    return {
        "ident": ident, "fn": fn, "md5": md5, "row": row, "payload": payload,
        "n": len(vals), "min": min(vals) if vals else None, "max": max(vals) if vals else None,
        "distinct": len(counts), "fill": top_n / len(vals) if vals else 1.0, "top_value": top_value,
        "zero_fill": counts.get(0, 0) / len(vals) if vals else 1.0, "hist": counts,
        "stats": m.jsonable(st),
    }


def main() -> int:
    sources, files_dir, samples_root, index_path, stats_path, jobs = sys.argv[1:7]
    defects = load_defects(Path(sources).with_name("defective_sources.tsv"))
    rows = [line.split("\t") for line in Path(sources).read_text().splitlines()[1:] if line]
    out_dir = Path(samples_root) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i16"):
        old.unlink()
    with concurrent.futures.ProcessPoolExecutor(int(jobs)) as pool:
        results = list(pool.map(process, [(r, files_dir, defects) for r in rows], chunksize=1))
    index_rows, excluded = [], []
    hist = collections.Counter()
    seen_sha = {}
    agg_stats = collections.Counter()
    for res in sorted(results, key=lambda r: r["ident"]):
        if "excluded" in res:
            excluded.append({"identifier": res["ident"], "reason": res["excluded"]})
            continue
        if res["fill"] >= FILL_LIMIT:
            excluded.append({"identifier": res["ident"], "reason": f"value {res['top_value']} fills {res['fill']:.3f}"})
            continue
        if res["n"] < MIN_VALUES or res["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"{res['ident']}: degenerate output ({res['n']} values, {res['distinct']} distinct)")
        sha = hashlib.sha256(res["payload"]).hexdigest()
        if sha in seen_sha:
            raise SystemExit(f"{res['ident']}: payload identical to {seen_sha[sha]}")
        seen_sha[sha] = res["ident"]
        name = f"{res['ident']}.i16"
        (out_dir / name).write_bytes(res["payload"])
        st, row = res["stats"], res["row"]
        hist.update(res["hist"])
        for k in ("pictures", "macroblocks", "skipped", "emitted", "field_mbs", "dual_prime_mbs",
                  "intra_mbs", "nomc_mbs", "coefficients", "slices", "es_bytes",
                  "legacy_vector_field_anomalies"):
            agg_stats[k] += st[k]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(res["payload"]),
            "value_count": res["n"],
            "min": res["min"],
            "max": res["max"],
            "distinct_values": res["distinct"],
            "top_value_fill": round(res["fill"], 6),
            "zero_fill": round(res["zero_fill"], 6),
            "sha256": sha,
            "source_identifier": res["ident"],
            "source_file": res["fn"],
            "source_md5": res["md5"],
            "source_size_bytes": int(row[2]),
            "year": row[4],
            "pictures": st["pictures"],
            "picture_types": st["picture_types"],
            "macroblocks": st["macroblocks"],
            "field_motion_macroblocks_not_emitted": st["field_mbs"],
            "legacy_vector_field_anomalies": st["legacy_vector_field_anomalies"],
            "duration_seconds": round(st["pictures"] * 1001 / 30000, 3),
        })
    if not index_rows:
        raise SystemExit("no samples")
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in index_rows]
    agg = hashlib.sha256()
    for r in index_rows:
        agg.update(r["sha256"].encode())
    total_vals = sum(sizes)
    stats = {
        "sources": len(rows),
        "sample_count": len(index_rows),
        "excluded": excluded,
        "total_values": total_vals,
        "total_size_bytes": 2 * total_vals,
        "median_values": statistics.median(sizes),
        "min_values": min(sizes),
        "max_values": max(sizes),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "global_zero_fill": round(hist.get(0, 0) / total_vals, 6),
        "global_distinct": len(hist),
        "abs_le_8_fraction": round(sum(v for k, v in hist.items() if abs(k) <= 8) / total_vals, 6),
        "odd_half_pel_fraction": round(sum(v for k, v in hist.items() if k & 1) / total_vals, 6),
        "decode_totals": dict(agg_stats),
        "aggregate_sha256": agg.hexdigest(),
        "source_bytes": sum(int(r[2]) for r in rows),
        "top_values": [[k, v] for k, v in hist.most_common(15)],
    }
    Path(stats_path).parent.mkdir(parents=True, exist_ok=True)
    Path(stats_path).write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "top_values"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
