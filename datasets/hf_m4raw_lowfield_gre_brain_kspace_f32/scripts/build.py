#!/usr/bin/env python3
"""Build interleaved re/im float32 k-space samples from the pinned M4Raw GRE files.

One sample per upstream H5 file (one GRE acquisition of one participant): the
complete `kspace` dataset, complex64 [18 slice, 4 coil, 256 FE, 256 PE],
written in native C order as interleaved (re, im) IEEE binary32 little-endian
values, i.e. exactly the bytes of h5py's `f['kspace'][:].tobytes()`.  Nothing
is rescaled, rounded, cropped or reordered.

Policy (fatal, never a silent drop; verify.py enforces the same):
  * every value finite (no NaN/Inf);
  * exact-zero fraction (+0.0 and -0.0) <= 0.40 (realized ~0.24: the
    zero-valued frequency-encode edge samples stored upstream are kept);
  * every one of the 256 PE lines and every (slice, coil) plane has nonzero
    values (GRE acquires all PE lines; acquisitions.tsv acquired_pe_lines=256);
  * phase-corrected regime: >= 50% of the nonzero values are non-integral
    (uncorrected files hold exact integer ADC counts and are not selected);
  * at least 1,000 distinct values among the first 1,048,576.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m4raw_h5  # noqa: E402
from validate_download import validate  # noqa: E402

DATASET_ID = "hf_m4raw_lowfield_gre_brain_kspace_f32"
SERIES_ID = "gre_kspace_complex64_reim_f32"
SHAPE = (18, 4, 256, 256)
VALUE_COUNT = 18 * 4 * 256 * 256 * 2
SAMPLE_BYTES = VALUE_COUNT * 4
EXPECTED_FILES = 24
MAX_ZERO_FRACTION = 0.40
MIN_NONINT_NONZERO_FRACTION = 0.50
MIN_DISTINCT = 1000


def lane_entropy(lane: bytes) -> float:
    n = len(lane)
    h = 0.0
    for v in range(256):
        c = lane.count(bytes((v,)))
        if c:
            p = c / n
            h -= p * math.log2(p)
    return h


def sample_stats(raw: bytes) -> dict[str, object]:
    if len(raw) != SAMPLE_BYTES:
        raise SystemExit(f"decoded size {len(raw)} != {SAMPLE_BYTES}")
    arr = array.array("f")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    n = len(arr)
    finite = sum(map(math.isfinite, arr))
    if finite != n:
        raise SystemExit(f"{n - finite} non-finite values")
    zeros = arr.count(0.0)
    integral = sum(map(float.is_integer, arr))
    nonzero = n - zeros
    nonint = n - integral
    lo, hi = min(arr), max(arr)
    min_nz_abs = min(abs(x) for x in arr if x)
    sumsq = math.fsum(x * x for x in arr)
    distinct = len(set(arr[:1 << 20]))
    # PE-line and (slice, coil) plane support.
    row = SHAPE[3] * 8  # bytes per FE row (256 complex values along PE)
    line_bytes = SHAPE[0] * SHAPE[1] * SHAPE[2] * 8
    empty_pe = [p for p in range(SHAPE[3])
                if b"".join(raw[p * 8 + b:: row] for b in range(8)).count(0) == line_bytes]
    plane = SHAPE[2] * SHAPE[3] * 8
    empty_planes = [k for k in range(SHAPE[0] * SHAPE[1])
                    if raw[k * plane:(k + 1) * plane].count(0) == plane]
    return {
        "value_count": n,
        "zero_count": zeros,
        "zero_fraction": zeros / n,
        "negative_zero_count": sum(1 for x in arr if x == 0.0 and math.copysign(1.0, x) < 0),
        "nonint_nonzero_fraction": nonint / nonzero if nonzero else 0.0,
        "integral_nonzero_count": integral - zeros,
        "min": lo,
        "max": hi,
        "peak_abs": max(hi, -lo),
        "min_nonzero_abs": min_nz_abs,
        "rms": math.sqrt(sumsq / n),
        "peak_to_rms": max(hi, -lo) / math.sqrt(sumsq / n),
        "distinct_first_1m": distinct,
        "byte_lane_entropy_bits": [round(lane_entropy(raw[b::4]), 4) for b in range(4)],
        "empty_pe_lines": empty_pe,
        "empty_slice_coil_planes": empty_planes,
    }


def check_policy(name: str, st: dict[str, object]) -> None:
    problems = []
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        problems.append(f"zero fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}")
    if st["nonint_nonzero_fraction"] < MIN_NONINT_NONZERO_FRACTION:
        problems.append(f"non-integral share of nonzero values {st['nonint_nonzero_fraction']:.4f} "
                        f"< {MIN_NONINT_NONZERO_FRACTION} (uncorrected integer-ADC regime)")
    if st["empty_pe_lines"]:
        problems.append(f"all-zero PE lines {st['empty_pe_lines'][:8]}")
    if st["empty_slice_coil_planes"]:
        problems.append(f"all-zero slice/coil planes {st['empty_slice_coil_planes']}")
    if st["distinct_first_1m"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct_first_1m']} distinct values")
    if st["min"] == st["max"]:
        problems.append("constant sample")
    if problems:
        raise SystemExit(f"{name}: policy violation: " + "; ".join(problems))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    repo = Path(args.repo_root)
    data_root = Path(args.data_dir) if Path(args.data_dir).is_absolute() else repo / args.data_dir
    recipe = Path(args.recipe_dir)
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)

    with (recipe / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    if len(sources) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv lists {len(sources)} files, expected {EXPECTED_FILES}")

    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    per_sample = []
    for k, src in enumerate(sources, 1):
        h5 = dl / "multicoil_gre" / Path(src["relative_path"]).name
        if not h5.is_file():
            raise SystemExit(f"missing local file {h5}; run download.sh first")
        validate(str(h5), int(src["bytes"]), src["sha256"], src["source_crc32"], decode=False)
        dec = m4raw_h5.decode_file(h5.read_bytes())
        ds = dec.dataset
        if ds.shape != SHAPE or ds.members != [("r", 0), ("i", 4)] or [f[0] for f in ds.filters] != [1]:
            raise SystemExit(f"{h5.name}: unexpected dataset {ds}")
        raw = dec.raw
        st = sample_stats(raw)
        check_policy(h5.name, st)
        name = f"{src['scan_id']}_GRE01.bin"
        tmp = out_dir / (name + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(out_dir / name)
        sha = hashlib.sha256(raw).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": (out_dir / name).relative_to(data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "shape": [18, 4, 256, 256, 2],
            "axes": ["slice", "coil", "frequency_encode", "phase_encode", "re_im"],
            "scan_id": src["scan_id"],
            "source_path": src["relative_path"],
            "source_sha256": src["sha256"],
            "sample_sha256": sha,
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "nonint_nonzero_fraction": round(st["nonint_nonzero_fraction"], 6),
            "peak_abs": st["peak_abs"],
            "rms": round(st["rms"], 6),
            "byte_lane_entropy_bits": st["byte_lane_entropy_bits"],
        }
        rows.append(row)
        per_sample.append({"scan_id": src["scan_id"], "chunks": dec.chunk_count,
                           "stored_chunk_bytes": dec.stored_bytes, **st})
        print(f"[{k}/{len(sources)}] {name}: zero={st['zero_fraction']:.4f} "
              f"nonint_nz={st['nonint_nonzero_fraction']:.4f} min={st['min']:.4f} max={st['max']:.4f} "
              f"rms={st['rms']:.3f} min_nz={st['min_nonzero_abs']:.3g} lanes={st['byte_lane_entropy_bits']} "
              f"deflate_ratio={len(raw) / dec.stored_bytes:.3f}", flush=True)

    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.rename(index_path)

    n_tot = sum(s["value_count"] for s in per_sample)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": n_tot,
        "zero_fraction": sum(s["zero_count"] for s in per_sample) / n_tot,
        "nonint_nonzero_fraction_min": min(s["nonint_nonzero_fraction"] for s in per_sample),
        "peak_abs_max": max(s["peak_abs"] for s in per_sample),
        "min_nonzero_abs_min": min(s["min_nonzero_abs"] for s in per_sample),
        "byte_lane_entropy_bits_mean": [round(sum(s["byte_lane_entropy_bits"][b] for s in per_sample) / len(per_sample), 4)
                                        for b in range(4)],
        "upstream_deflate_ratio": sum(r["sample_size_bytes"] for r in rows) / sum(s["stored_chunk_bytes"] for s in per_sample),
        "per_sample": per_sample,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_sample"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
