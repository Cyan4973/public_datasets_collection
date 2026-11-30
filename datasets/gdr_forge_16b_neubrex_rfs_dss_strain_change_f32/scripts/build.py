#!/usr/bin/env python3
"""Decode the two pinned RFS-DSS strain-change HDF5 files into one float32
sample per selected scan (row of /data), plus the sample index and ingest
statistics.  Local files only."""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import mmap
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dss_h5  # noqa: E402
from common import (DATASET_ID, EXPECTED_DATA_ATTRS, FILES, LATTICE_STEP, NCOLS,  # noqa: E402
                    ROOT_LINKS, SERIES_ID, STRIDE, sample_name, selected_rows)


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def lattice_fraction(values) -> float:
    """Fraction of values within 1e-3 lattice steps of an integer multiple of 4/61."""
    hit = 0
    for x in values:
        k = x / LATTICE_STEP
        if abs(k - round(k)) < 1e-3:
            hit += 1
    return hit / len(values)


NOISE_BLOCK = 100          # depth points per block
NOISE_JUMP_UE = 100.0      # median |adjacent difference| above which a block is noise-like


def noise_onset_index(values) -> int:
    """Start index of the trailing run of noise-like depth blocks (len(values) if none).

    Descriptive statistic only (recorded in ingest_stats.json); it does not
    change any sample.  A block is noise-like when the median absolute
    difference between adjacent depth points exceeds NOISE_JUMP_UE.
    """
    n = len(values)
    onset = n
    for start in range(((n - 1) // NOISE_BLOCK) * NOISE_BLOCK, -1, -NOISE_BLOCK):
        seg = values[start : min(n, start + NOISE_BLOCK + 1)]
        diffs = sorted(abs(seg[i + 1] - seg[i]) for i in range(len(seg) - 1))
        if not diffs or diffs[len(diffs) // 2] <= NOISE_JUMP_UE:
            break
        onset = start
    return onset


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    data_root = data_dir if data_dir.is_absolute() else Path(args.repo_root) / data_dir
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (data_root / "samples" / DATASET_ID, index_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filt_dir.mkdir(parents=True)

    records = []
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "stride": STRIDE, "files": [], "dropped": []}
    for part, fname, size, nrows, chunk, t_first, t_last in FILES:
        path = dl / fname
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"FATAL: missing or wrong-size {path}")
        with open(path, "rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            reader, links = dss_h5.open_file(mm)
            if sorted(links) != ROOT_LINKS:
                raise SystemExit(f"FATAL: {fname}: root links {sorted(links)} != {ROOT_LINKS}")
            ds = reader.dataset("data", links["data"])
            if ds.shape != (nrows, NCOLS) or ds.typecode != "f" or ds.chunk_shape != chunk:
                raise SystemExit(f"FATAL: {fname}: /data shape {ds.shape} type {ds.typecode} chunk {ds.chunk_shape}")
            if [f[0] for f in ds.filters] != [dss_h5.FILTER_DEFLATE]:
                raise SystemExit(f"FATAL: {fname}: filters {ds.filters}")
            attrs = reader.attributes(ds)
            for k, v in EXPECTED_DATA_ATTRS.items():
                if attrs.get(k) != v:
                    raise SystemExit(f"FATAL: {fname}: attribute {k}={attrs.get(k)!r} != {v!r}")
            depth = array.array("f", dss_h5.decode_1d(reader, reader.dataset("depth", links["depth"])))
            stamps = array.array("d", dss_h5.decode_1d(reader, reader.dataset("stamps_unix", links["stamps_unix"])))
            if len(depth) != NCOLS or len(stamps) != nrows:
                raise SystemExit(f"FATAL: {fname}: depth/stamps lengths {len(depth)}/{len(stamps)}")
            if int(stamps[0]) != t_first or int(stamps[-1]) != t_last:
                raise SystemExit(f"FATAL: {fname}: stamp range {stamps[0]}..{stamps[-1]} != pins")
            if any(stamps[i + 1] <= stamps[i] for i in range(nrows - 1)):
                raise SystemExit(f"FATAL: {fname}: stamps_unix not strictly increasing")
            want = set(selected_rows(nrows))
            kept = dropped = 0
            row0_zero = None
            lattice = []
            zero_fracs = []
            onsets = []
            row_bytes = NCOLS * 4
            for r0, nr, block in dss_h5.iter_row_blocks(reader, ds):
                if r0 == 0:
                    row0 = array.array("f", block[:row_bytes])
                    row0_zero = row0.count(0.0) == NCOLS
                for i in range(nr):
                    r = r0 + i
                    if r not in want:
                        continue
                    raw = block[i * row_bytes : (i + 1) * row_bytes]
                    v = array.array("f", raw)
                    total = sum(v)
                    if total != total or total in (float("inf"), float("-inf")):
                        stats["dropped"].append({"file": part, "row": r, "reason": "non-finite value"})
                        dropped += 1
                        continue
                    lo, hi = min(v), max(v)
                    if lo == hi:
                        stats["dropped"].append({"file": part, "row": r, "reason": "constant row"})
                        dropped += 1
                        continue
                    zf = v.count(0.0) / NCOLS
                    zero_fracs.append(zf)
                    if len(zero_fracs) % 10 == 1:
                        lattice.append(lattice_fraction(v))
                    onset = noise_onset_index(v)
                    onsets.append(onset)
                    name = sample_name(part, r)
                    (out_dir / name).write_bytes(raw)
                    records.append({
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                        "numeric_kind": "float",
                        "bit_width": 32,
                        "endianness": "little",
                        "element_size_bytes": 4,
                        "sample_size_bytes": row_bytes,
                        "value_count": NCOLS,
                        "source_file": fname,
                        "source_row": r,
                        "stamp_unix_us": int(stamps[r]),
                        "min": f32(lo),
                        "max": f32(hi),
                        "zero_fraction": round(zf, 6),
                        "noise_tail_onset_index": onset,
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    })
                    kept += 1
            if row0_zero is not True:
                raise SystemExit(f"FATAL: {fname}: row 0 is not the all-zero reference scan")
            mm.close()
        depth_steps = [depth[i + 1] - depth[i] for i in range(NCOLS - 1)]
        tails = [o for o in onsets if o < NCOLS]
        stats["files"].append({
            "part": part, "file": fname, "size_bytes": size, "rows": nrows, "cols": NCOLS,
            "chunk": list(chunk), "filters": [[fid, flags, list(vals)] for fid, flags, vals in ds.filters],
            "attributes": attrs,
            "depth_ft_first": depth[0], "depth_ft_last": depth[-1],
            "depth_step_ft_min": min(depth_steps), "depth_step_ft_max": max(depth_steps),
            "stamp_unix_us_first": int(stamps[0]), "stamp_unix_us_last": int(stamps[-1]),
            "row0_all_zero_reference": row0_zero,
            "selected_rows": len(want), "kept": kept, "dropped": dropped,
            "zero_fraction_mean": sum(zero_fracs) / len(zero_fracs) if zero_fracs else None,
            "zero_fraction_max": max(zero_fracs) if zero_fracs else None,
            "lattice_fraction_min": min(lattice) if lattice else None,
            "lattice_rows_checked": len(lattice),
            "noise_tail_rule": f"trailing {NOISE_BLOCK}-point blocks with median |adjacent diff| > {NOISE_JUMP_UE} ue",
            "noise_tail_onset_ft_min": depth[min(tails)] if tails else None,
            "noise_tail_onset_ft_median": depth[sorted(tails)[len(tails) // 2]] if tails else None,
            "noise_tail_onset_ft_max": depth[max(tails)] if tails else None,
            "noise_tail_value_fraction_mean": sum(NCOLS - o for o in onsets) / (NCOLS * len(onsets)) if onsets else None,
            "samples_without_noise_tail": sum(1 for o in onsets if o == NCOLS),
        })
        print(f"{part}: rows={nrows} selected={len(want)} kept={kept} dropped={dropped} "
              f"zero_frac_mean={stats['files'][-1]['zero_fraction_mean']} lattice_min={stats['files'][-1]['lattice_fraction_min']} "
              f"noise_tail_frac_mean={stats['files'][-1]['noise_tail_value_fraction_mean']} "
              f"onset_ft median={stats['files'][-1]['noise_tail_onset_ft_median']}")

    with open(index_dir / "samples.jsonl", "w") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    stats["sample_count"] = len(records)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in records)
    stats["value_count"] = sum(r["value_count"] for r in records)
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(f"samples={stats['sample_count']} bytes={stats['total_size_bytes']} values={stats['value_count']}")
    if stats["total_size_bytes"] > 1_000_000_000:
        raise SystemExit("FATAL: primary output exceeds 1 GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
