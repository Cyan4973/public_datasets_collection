"""Build the TUM VI imu-static samples from the local prefix file.

usage: build.py <data_root> <recipe_dir>

Columns 1 (gyro_x) and 6 (accel_z) of the 15,000,000 leading rows are written
as one raw little-endian float64 sample each, plus column 0 (timestamp) as an
auxiliary sample. Values are the source doubles, unchanged and in stored order
(the bytes are sliced out of the rows, never recomputed from k*step). Any
non-finite value, any off-lattice gyro/accel value or any non-increasing
timestamp is fatal.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imu_common as C  # noqa: E402


def main() -> int:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    src = os.path.join(data_root, "downloads", C.DATASET_ID, C.PREFIX_NAME)
    if os.path.getsize(src) != C.PREFIX_BYTES:
        raise C.ValidationError(f"{src}: size {os.path.getsize(src)} != {C.PREFIX_BYTES}")
    sample_root = os.path.join(data_root, "samples", C.DATASET_ID)
    index_dir = os.path.join(data_root, "index", C.DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", C.DATASET_ID)
    for d in (index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)

    outs, tmp_paths, final_paths, stats = {}, {}, {}, {}
    for sid, col, role, step in C.SERIES:
        d = os.path.join(sample_root, sid)
        os.makedirs(d, exist_ok=True)
        for stale in os.listdir(d):
            if stale.endswith(".bin") or stale.endswith(".tmp"):
                os.remove(os.path.join(d, stale))
        final_paths[sid] = os.path.join(d, C.SAMPLE_NAME)
        tmp_paths[sid] = final_paths[sid] + ".tmp"
        outs[sid] = open(tmp_paths[sid], "wb")
        stats[sid] = {"sha": hashlib.sha256(), "n": 0, "min": math.inf, "max": -math.inf,
                      "distinct": set(), "f32": 0, "exact_kstep": 0}

    isfinite = math.isfinite
    last_t = -math.inf
    dt_min, dt_max, gaps = math.inf, -math.inf, 0
    for first, a in C.iter_row_chunks(src, C.PREFIX_ROWS):
        for sid, col, role, step in C.SERIES:
            v = a[col::8]
            st = stats[sid]
            if step is not None:
                fails = C.lattice_failures(v, step)
                if fails:
                    raise C.ValidationError(f"{sid}: off-lattice/non-finite value {fails[0]!r} in rows {first}..")
                st["distinct"].update(v)
                st["f32"] += sum(1 for x in v if C.f32_exact(x))
                st["exact_kstep"] += sum(1 for x in v if round(x / step) * step == x)
            else:
                prev = last_t
                for i, x in enumerate(v):
                    if not (isfinite(x) and x > prev):
                        raise C.ValidationError(f"timestamp not finite/increasing at row {first + i}: {prev} -> {x}")
                    if prev != -math.inf:
                        dt = x - prev
                        dt_min = min(dt_min, dt)
                        dt_max = max(dt_max, dt)
                        if dt > 0.0075:
                            gaps += 1
                    prev = x
                last_t = prev
            st["n"] += len(v)
            st["min"] = min(st["min"], min(v))
            st["max"] = max(st["max"], max(v))
            out = array("d", v)
            if sys.byteorder != "little":
                out.byteswap()
            b = out.tobytes()
            st["sha"].update(b)
            outs[sid].write(b)

    rows = []
    for sid, col, role, step in C.SERIES:
        outs[sid].close()
        os.replace(tmp_paths[sid], final_paths[sid])
        st = stats[sid]
        size = os.path.getsize(final_paths[sid])
        if st["n"] != C.PREFIX_ROWS or size != 8 * C.PREFIX_ROWS:
            raise C.ValidationError(f"{sid}: wrote {st['n']} values / {size} bytes")
        row = {
            "dataset_id": C.DATASET_ID,
            "series_id": sid,
            "role": role,
            "sample_path": os.path.relpath(final_paths[sid], data_root),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": size,
            "value_count": st["n"],
            "min": st["min"],
            "max": st["max"],
            "sha256": st["sha"].hexdigest(),
            "source_file": C.SOURCE_NAME,
            "source_column": col,
            "source_rows": f"0-{C.PREFIX_ROWS - 1}",
        }
        if step is not None:
            row["distinct_values"] = len(st["distinct"])
            row["float32_exact_share"] = round(st["f32"] / st["n"], 6)
            row["lattice_step"] = step
            row["k_min"] = round(st["min"] / step)
            row["k_max"] = round(st["max"] / step)
            row["exact_k_times_step_share"] = round(st["exact_kstep"] / st["n"], 6)
        rows.append(row)
        print(f"{sid}: {st['n']} values, {size} bytes, min {st['min']!r} max {st['max']!r}"
              + (f", distinct {row['distinct_values']}, f32-exact {row['float32_exact_share']},"
                 f" k*step==x share {row['exact_k_times_step_share']}" if step is not None else ""))

    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    build_stats = {"rows": C.PREFIX_ROWS, "last_timestamp_s": last_t, "dt_min_s": dt_min,
                   "dt_max_s": dt_max, "gaps_over_7.5ms": gaps,
                   "series": {r["series_id"]: {k: r[k] for k in r if k not in ("dataset_id",)} for r in rows}}
    with open(os.path.join(filtered_dir, "build_stats.json"), "w") as fh:
        json.dump(build_stats, fh, indent=1, sort_keys=True)
    print(f"timestamps: last {last_t:.6f} s, dt [{dt_min:.6f}, {dt_max:.6f}] s, gaps>7.5ms {gaps}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except C.ValidationError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
