"""Build hf_grandtour_zed2i_stereo_depth_mm_u16 from the downloaded windows.

For each (mission, fraction) window listed by sources.tsv x {25, 50, 75}:
resync to the first complete zed2i_depth_image/NNNNNN.png member, decode the
16-bit grayscale PNG, and write the 1920x1080 depth raster row-major as raw
little-endian uint16 (values untouched, 0 = invalid kept in place).

Exclusions (logged in build_stats.json; none are expected to fire often):
  - frame with >= 80 % zero (invalid) pixels, or < 256 distinct values
  - near-duplicate of an earlier kept pick of the same mission (static robot):
    on a fixed 1-in-97 pixel lattice, >= 95 % of pixels agree (both 0, or
    |a-b| <= max(5 mm, 1 %))
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zedlib  # noqa: E402

DATASET_ID = "hf_grandtour_zed2i_stereo_depth_mm_u16"
SERIES_ID = "zed2i_depth_mm_u16"
FRACTIONS = (25, 50, 75)
MAX_ZERO_FRACTION = 0.80
MIN_DISTINCT = 256
LATTICE = 97
DUP_AGREE = 0.95
MAX_PRIMARY_BYTES = 1_000_000_000


def agree(a, b) -> float:
    n = ok = 0
    for x, y in zip(a, b):
        n += 1
        if x == 0 or y == 0:
            ok += (x == y)
        elif abs(x - y) <= max(5, 0.01 * max(x, y)):
            ok += 1
    return ok / n


def work(job):
    mission, frac, wpath, out_path = job
    win = Path(wpath).read_bytes()
    m = zedlib.find_member(win)
    if m is None:
        raise RuntimeError(f"no complete depth member in {wpath}")
    png = win[m["data_offset"]:m["data_offset"] + m["size"]]
    vals = zedlib.decode_png_gray16(png)
    if len(vals) != zedlib.WIDTH * zedlib.HEIGHT:
        raise RuntimeError("bad value count")
    zeros = vals.count(0)
    distinct = len(set(vals))
    lattice = list(vals[::LATTICE])
    nonzero = [v for v in vals if v]
    if sys.byteorder != "little":
        vals.byteswap()
    blob = vals.tobytes()
    Path(out_path).write_bytes(blob)
    return {
        "mission": mission, "fraction_pct": frac, "member": m["name"],
        "member_sha256": hashlib.sha256(png).hexdigest(), "member_size": m["size"],
        "window": Path(wpath).name, "tmp_path": out_path,
        "sample_sha256": hashlib.sha256(blob).hexdigest(),
        "zero_fraction": zeros / len(vals), "distinct_values": distinct,
        "min": min(vals), "max": max(vals),
        "nonzero_min": min(nonzero) if nonzero else 0,
        "lattice": lattice,
    }


def main():
    recipe = Path(sys.argv[1])
    data_root = Path(os.environ["DATA_ROOT"])
    ddir = data_root / "downloads" / DATASET_ID / "windows"
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    fdir = data_root / "filtered" / DATASET_ID
    idir = data_root / "index" / DATASET_ID
    shutil.rmtree(data_root / "samples" / DATASET_ID, ignore_errors=True)
    for d in (sdir, fdir, idir):
        d.mkdir(parents=True, exist_ok=True)

    jobs = []
    for r in csv.DictReader(open(recipe / "sources.tsv"), delimiter="\t"):
        for f in FRACTIONS:
            w = ddir / f"{r['mission']}__p{f}.win"
            if not (w.is_file() and (ddir / f"{r['mission']}__p{f}.ok").is_file()):
                raise SystemExit(f"FATAL: missing window {w}; run download.sh")
            jobs.append((r["mission"], f, str(w), str(sdir / f"{r['mission']}__p{f}.tmp")))

    nproc = min(16, os.cpu_count() or 1)
    with Pool(nproc) as pool:
        results = pool.map(work, jobs, chunksize=1)

    rows, excluded = [], []
    kept_by_mission: dict[str, list[dict]] = {}
    total = 0
    dup_scores = []
    for res in results:
        reason = None
        if res["zero_fraction"] >= MAX_ZERO_FRACTION:
            reason = f"zero_fraction {res['zero_fraction']:.3f} >= {MAX_ZERO_FRACTION}"
        elif res["distinct_values"] < MIN_DISTINCT:
            reason = f"distinct_values {res['distinct_values']} < {MIN_DISTINCT}"
        else:
            for prev in kept_by_mission.get(res["mission"], []):
                s = agree(res["lattice"], prev["lattice"])
                dup_scores.append({"mission": res["mission"], "a": prev["member"], "b": res["member"], "agree": round(s, 4)})
                if s >= DUP_AGREE:
                    reason = f"near-duplicate of {prev['member']} (agree {s:.3f})"
                    break
        tmp = Path(res["tmp_path"])
        if reason:
            tmp.unlink()
            excluded.append({"mission": res["mission"], "fraction_pct": res["fraction_pct"],
                             "member": res["member"], "reason": reason})
            continue
        kept_by_mission.setdefault(res["mission"], []).append(res)
        frame = Path(res["member"]).stem
        out = sdir / f"{res['mission']}_{frame}.bin"
        if out.exists():
            raise SystemExit(f"FATAL: duplicate sample name {out}")
        tmp.rename(out)
        size = out.stat().st_size
        total += size
        if total > MAX_PRIMARY_BYTES:
            raise SystemExit("FATAL: primary output exceeds 1 GB cap")
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": size,
            "value_count": zedlib.WIDTH * zedlib.HEIGHT,
            "sample_geometry": "2d_raster", "sample_rank": 2,
            "sample_shape": [zedlib.HEIGHT, zedlib.WIDTH], "sample_axes": ["y", "x"],
            "natural_record_kind": "zed2i_stereo_depth_frame",
            "mission": res["mission"], "fraction_pct": res["fraction_pct"],
            "source_member": res["member"], "source_member_size": res["member_size"],
            "source_member_sha256": res["member_sha256"], "source_window": res["window"],
            "sample_sha256": res["sample_sha256"],
            "min": res["min"], "max": res["max"], "nonzero_min": res["nonzero_min"],
            "zero_fraction": round(res["zero_fraction"], 6), "distinct_values": res["distinct_values"],
        })
    if len({r["sample_sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: byte-identical samples")
    if len(rows) < 20:
        raise SystemExit(f"FATAL: only {len(rows)} frames kept")
    with open(idir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    zf = sorted(r["zero_fraction"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID, "windows": len(jobs), "kept": len(rows), "excluded": excluded,
        "primary_bytes": total, "missions_kept": len(kept_by_mission),
        "zero_fraction_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]],
        "max_value": max(r["max"] for r in rows),
        "max_same_mission_agree": max((d["agree"] for d in dup_scores), default=None),
        "same_mission_agree": dup_scores,
    }
    (fdir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"built samples={len(rows)} excluded={len(excluded)} primary_bytes={total} "
          f"missions={len(kept_by_mission)} zero_frac(min/med/max)={zf[0]:.3f}/{zf[len(zf)//2]:.3f}/{zf[-1]:.3f} "
          f"max_agree={stats['max_same_mission_agree']}")
    for e in excluded:
        print(f"excluded: {e}")


if __name__ == "__main__":
    main()
