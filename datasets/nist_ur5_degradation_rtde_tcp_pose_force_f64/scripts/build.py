"""Build the UR5 actual-TCP-pose float64 samples from local run files only.

usage: build.py <DATA_ROOT> <RECIPE_DIR>

One sample per run file (18 runs): ROBOT_CARTESIAN_COORD_TOOL (group 10 of
each line: x, y, z in m and rx, ry, rz rotation vector in rad) for every row,
in file order, row-major [rows, 6], packed as little-endian IEEE float64.
"""

import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rtde_rows  # noqa: E402

DATASET_ID = "nist_ur5_degradation_rtde_tcp_pose_force_f64"
SERIES_ID = "tcp_pose"
PERIOD = 0.008


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def f64(x):
    return struct.unpack("<d", struct.pack("<d", x))[0]


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    rtde_rows.check_header(os.path.join(dl, "ur5testresult_header.xlsx"))
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))

    sources = read_sources(recipe_dir)
    if len(sources) != 18:
        raise SystemExit("FATAL: sources.tsv lists %d runs, expected 18" % len(sources))
    index_rows = []
    stats = []
    for src in sources:
        path = os.path.join(dl, "runs", src["file_name"])
        if not os.path.isfile(path):
            raise SystemExit("FATAL: missing %s; run download.sh" % path)
        if os.path.getsize(path) != int(src["size_bytes"]):
            raise SystemExit("FATAL: %s size changed" % path)
        values = []
        times = []
        for _no, groups in rtde_rows.iter_rows(path):
            values.extend(groups[rtde_rows.POSE_GROUP])
            times.append(groups[rtde_rows.TIME_GROUP][0])
        rows = len(times)
        if rows < 5000:
            raise SystemExit("FATAL: %s has %d rows" % (path, rows))
        gaps = sum(1 for a, b in zip(times, times[1:]) if abs((b - a) - PERIOD) > 5e-5)
        if any(not b > a for a, b in zip(times, times[1:])):
            raise SystemExit("FATAL: %s ROBOT_TIME not increasing" % path)
        payload = struct.pack("<%dd" % len(values), *values)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, src["run_id"] + ".bin")
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(payload)
        lanes = [values[k::6] for k in range(6)]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "shape": [rows, 6],
            "axes": ["row_8ms", "x_m,y_m,z_m,rx_rad,ry_rad,rz_rad"],
            "run_id": src["run_id"],
            "start": src["start"],
            "speed": src["speed"],
            "payload_lb": float(src["payload_lb"]),
            "replicate": int(src["replicate"]),
            "source_file": src["file_name"],
            "robot_time_first_s": times[0],
            "robot_time_last_s": times[-1],
            "time_gaps_off_8ms": gaps,
            "lane_min": [f64(min(l)) for l in lanes],
            "lane_max": [f64(max(l)) for l in lanes],
            "min": f64(min(values)),
            "max": f64(max(values)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        stats.append({"run_id": src["run_id"], "rows": rows, "gaps": gaps,
                      "distinct_fraction": round(len(set(values)) / len(values), 4)})
        print("built %s rows=%d values=%d bytes=%d gaps=%d" % (src["run_id"], rows, len(values), len(payload), gaps))

    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {"samples": len(index_rows), "total_size_bytes": total,
               "total_values": sum(r["value_count"] for r in index_rows), "runs": stats}
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print("build summary samples=%d total_size_bytes=%d total_values=%d"
          % (summary["samples"], total, summary["total_values"]))


if __name__ == "__main__":
    main()
