#!/usr/bin/env python3
"""Re-derive every sample with the independent decoder and check index + manifest.

usage: verify_samples.py <recipe_dir> <data_root> <jobs>
"""
from __future__ import annotations

import json
import sys
import tomllib
import zlib
from array import array
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_decode  # noqa: E402

DATASET_ID = "ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16"
SERIES_ID = "mp3_quantized_spectral_lines_ch0_i16"
MAX_ABS = 8206


def check_one(args: tuple) -> dict:
    src, idx_row, data_root = args
    mp3 = Path(data_root) / "downloads" / DATASET_ID / "files" / f"{int(src['zip_index']):03d}.mp3"
    data = mp3.read_bytes()
    if len(data) != int(src["size_bytes"]) or f"{zlib.crc32(data):08x}" != src["crc32"]:
        return {"error": f"{mp3}: size/CRC-32 differs from sources.tsv"}
    try:
        vals = verify_decode.decode_ch0(data)
    except verify_decode.DecodeError as exc:
        return {"error": f"{src['member']}: independent decode failed: {exc}"}
    if sys.byteorder != "little":
        vals.byteswap()
    want = vals.tobytes()
    if sys.byteorder != "little":
        vals.byteswap()
    sample = Path(data_root) / idx_row["sample_path"]
    got = sample.read_bytes()
    if got != want:
        return {"error": f"{idx_row['sample_path']}: bytes differ from the independent re-derivation"}
    n = len(vals)
    errs = []
    if n != int(idx_row["value_count"]) or n * 2 != int(idx_row["sample_size_bytes"]) or n % 576:
        errs.append("value_count/sample_size mismatch")
    if n // 1152 != int(src["info_frames"]):
        errs.append(f"{n // 1152} frames != Info count {src['info_frames']}")
    lo, hi = min(vals), max(vals)
    if (lo, hi) != (idx_row["min"], idx_row["max"]):
        errs.append(f"min/max {lo}/{hi} != index {idx_row['min']}/{idx_row['max']}")
    if max(-lo, hi) > MAX_ABS:
        errs.append(f"|ix| > {MAX_ABS}")
    c = Counter(vals)
    top_value, top_count = c.most_common(1)[0]
    if top_count / n >= 0.80:
        errs.append(f"value {top_value} fills {top_count / n:.1%} of the sample")
    if len(c) < 200:
        errs.append(f"only {len(c)} distinct values")
    over = sum(cnt for v, cnt in c.items() if abs(v) > 127)
    if over == 0:
        errs.append("no |value| > 127: not a 16-bit regime")
    # per-granule degeneracy: the 576-line vectors must not all be identical
    if vals[0:576] == vals[n // 2 - (n // 2) % 576:n // 2 - (n // 2) % 576 + 576] == vals[n - 576:n]:
        errs.append("granule vectors look constant")
    if errs:
        return {"error": f"{idx_row['sample_path']}: " + "; ".join(errs)}
    return {"values": n, "bytes": n * 2, "zeros": c[0], "over127": over, "distinct": len(c)}


def main(argv: list[str]) -> int:
    recipe, data_root, jobs = Path(argv[1]), Path(argv[2]), int(argv[3])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = series[0]
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("int", 16, "little", "primary"):
        raise SystemExit("manifest series typing mismatch")
    lines = (recipe / "sources.tsv").read_text().splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, l.split("\t"))) for l in lines[1:]]
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    by_idx = {int(r["zip_index"]): r for r in rows}
    if len(by_idx) != len(rows):
        raise SystemExit("duplicate zip_index in the index")
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"), ("bit_width", 16),
                     ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                raise SystemExit(f"index row {r.get('sample_path')}: {k}={r.get(k)!r}, expected {v!r}")
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory does not match the index (stray or missing files)")
    jobs_args = [(src, by_idx[int(src["zip_index"])], str(data_root)) for src in sources]
    with Pool(jobs) as pool:
        results = pool.map(check_one, jobs_args, chunksize=1)
    errors = [r["error"] for r in results if "error" in r]
    if errors:
        raise SystemExit("FATAL:\n  " + "\n  ".join(errors))
    values = sum(r["values"] for r in results)
    size = sum(r["bytes"] for r in results)
    if s["sample_count"] != len(results) or s["total_size_bytes"] != size:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(results)}/{size}")
    counts = sorted(r["values"] for r in results)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000 or size > 1_000_000_000:
        raise SystemExit(f"floor/cap violated: median {median}, bytes {size}")
    zeros = sum(r["zeros"] for r in results)
    over = sum(r["over127"] for r in results)
    print(f"verify ok: samples={len(results)} values={values} bytes={size} median_values={median} "
          f"zero_fraction={zeros / values:.4f} abs_over_127_fraction={over / values:.4f} "
          f"min_distinct={min(r['distinct'] for r in results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
