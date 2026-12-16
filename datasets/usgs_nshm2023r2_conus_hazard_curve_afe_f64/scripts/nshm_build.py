#!/usr/bin/env python3
"""Build float64 hazard-curve AFE samples from validated NSHM curves.csv member ranges.

One sample per (site class, IMT) curves.csv: all site rows in source order, the
20 annual-frequency-of-exceedance values of each row in header (IML) order,
packed as little-endian IEEE-754 float64.  lon/lat and the IML header are
metadata (recorded in the index / stats), not payload.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nshm_zip  # noqa: E402

DATASET_ID = "usgs_nshm2023r2_conus_hazard_curve_afe_f64"
SERIES_ID = "nshm_conus_hazard_curve_afe_f64"
LEVELS = 20


def on_lattice(text: bytes) -> bool:
    value = float(text)
    return math.isfinite(value) and abs(value * 20.0 - round(value * 20.0)) < 1e-6


def iter_lines(path: Path, member: dict):
    pending = b""
    for chunk in nshm_zip.iter_member_text(path, member):
        pending += chunk
        lines = pending.split(b"\n")
        pending = lines.pop()
        yield from lines
    if pending:
        yield pending


def build_one(path: Path, member: dict, out_path: Path) -> dict:
    values = array.array("d")
    site_digest = hashlib.sha256()
    lines = iter_lines(path, member)
    header = next(lines).rstrip(b"\r").decode("ascii").split(",")
    if header[:2] != ["lon", "lat"] or len(header) != 2 + LEVELS:
        raise SystemExit(f"{member['key']}: unexpected header {header!r}")
    levels = [float(x) for x in header[2:]]
    if levels[0] <= 0 or any(b <= a for a, b in zip(levels, levels[1:])):
        raise SystemExit(f"{member['key']}: IML header not strictly increasing positive")
    rows = 0
    zeros = 0
    for lineno, line in enumerate(lines, start=2):
        line = line.rstrip(b"\r")
        if not line:
            raise SystemExit(f"{member['key']}: blank line {lineno}")
        fields = line.split(b",")
        if len(fields) != 2 + LEVELS:
            raise SystemExit(f"{member['key']}: line {lineno} has {len(fields)} fields")
        if not (on_lattice(fields[0]) and on_lattice(fields[1])):
            raise SystemExit(f"{member['key']}: line {lineno} site not on the 0.05-degree lattice")
        site_digest.update(fields[0] + b"," + fields[1] + b"\n")
        curve = []
        for raw in fields[2:]:
            if not raw:
                raise SystemExit(f"{member['key']}: empty AFE field on line {lineno} (missing values are fatal)")
            v = float(raw)
            if not math.isfinite(v) or v < 0.0:
                raise SystemExit(f"{member['key']}: invalid AFE {raw!r} on line {lineno}")
            curve.append(v)
        for a, b in zip(curve, curve[1:]):
            if b > a:
                raise SystemExit(f"{member['key']}: non-monotone hazard curve on line {lineno}")
        zeros += curve.count(0.0)
        values.extend(curve)
        rows += 1
    if rows == 0:
        raise SystemExit(f"{member['key']}: no site rows")
    if sys.byteorder != "little":
        values.byteswap()
    payload = values.tobytes()
    tmp = out_path.with_suffix(".part")
    tmp.write_bytes(payload)
    tmp.replace(out_path)
    if sys.byteorder != "little":
        values.byteswap()
    vmin = min(values)
    vmax = max(values)
    if vmin == vmax:
        raise SystemExit(f"{member['key']}: constant sample")
    return {
        "rows": rows,
        "value_count": len(values),
        "sample_size_bytes": len(payload),
        "min_value": vmin,
        "max_value": vmax,
        "zero_count": zeros,
        "distinct_values_first_1m": len(set(values[:1_000_000])),
        "iml_header_g": header[2:],
        "site_sequence_sha256": site_digest.hexdigest(),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--members", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    members = nshm_zip.load_members(Path(args.members))
    dl_manifest = json.loads((downloads / "download_manifest.json").read_text(encoding="utf-8"))
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    stats_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, stats_dir):
        d.mkdir(parents=True, exist_ok=True)
    keep = {f"{m['key']}.f64" for m in members}
    for stale in sample_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    index_rows = []
    stats = []
    for m in members:
        src = downloads / "members" / f"{m['key']}.zipmember"
        if dl_manifest.get(m["key"], {}).get("range_bytes") != m["range_bytes"]:
            raise SystemExit(f"{m['key']}: download manifest missing or stale; rerun download.sh")
        out = sample_dir / f"{m['key']}.f64"
        info = build_one(src, m, out)
        rel = out.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": info["sample_size_bytes"],
            "value_count": info["value_count"],
            "site_class": m["site_class"],
            "vs30_m_s": m["vs30_m_s"],
            "imt": m["imt"],
            "site_count": info["rows"],
            "curve_levels": LEVELS,
            "iml_header_g": info["iml_header_g"],
            "afe_unit": "1/yr",
            "min_value": info["min_value"],
            "max_value": info["max_value"],
            "zero_count": info["zero_count"],
            "sha256": info["sha256"],
            "site_sequence_sha256": info["site_sequence_sha256"],
            "source_zip": m["zip_name"],
            "source_member": m["member_name"],
            "source_member_crc32": f"{m['crc32']:08x}",
        }
        index_rows.append(row)
        stats.append({"key": m["key"], **info})
        print(f"sample={m['key']} sites={info['rows']} values={info['value_count']} bytes={info['sample_size_bytes']} "
              f"min={info['min_value']!r} max={info['max_value']!r} zeros={info['zero_count']}", flush=True)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "site_sequences_identical": len({s["site_sequence_sha256"] for s in stats}) == 1,
        "samples": stats,
    }
    (stats_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"build_summary samples={summary['sample_count']} total_bytes={summary['total_size_bytes']} "
          f"total_values={summary['total_values']} site_sequences_identical={summary['site_sequences_identical']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
