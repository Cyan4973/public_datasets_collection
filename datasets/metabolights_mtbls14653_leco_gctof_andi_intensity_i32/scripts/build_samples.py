#!/usr/bin/env python3
"""Build MTBLS14653 samples: one little-endian int32 intensity_values array per run.

Usage: build_samples.py DATA_ROOT RECIPE_DIR
"""
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import andi_cdf  # noqa: E402

ID = "metabolights_mtbls14653_leco_gctof_andi_intensity_i32"
SERIES = "intensity_i32"


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    lines = open(os.path.join(recipe_dir, "runs.tsv"), encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    runs = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    cdf_dir = os.path.join(data_root, "downloads", ID, "cdf")
    out_dir = os.path.join(data_root, "samples", ID, SERIES)
    idx_dir = os.path.join(data_root, "index", ID)
    flt_dir = os.path.join(data_root, "filtered", ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    if sys.byteorder != "little":
        raise SystemExit("FATAL: build assumes a little-endian host for array.tobytes()")

    rows, stats_all = [], []
    tot_vals = tot_gt16 = tot_gt8 = 0
    gmax = 0
    for r in runs:
        run = r["run"]
        path = os.path.join(cdf_dir, run + ".cdf")
        data = open(path, "rb").read()
        if len(data) != int(r["size_bytes"]):
            raise SystemExit(f"FATAL: {run}: size {len(data)} != pinned {r['size_bytes']}")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            raise SystemExit(f"FATAL: {run}: sha256 mismatch")
        try:
            inten, st, _ = andi_cdf.decode_run(data)
        except andi_cdf.FormatError as e:
            raise SystemExit(f"FATAL: {run}: {e}")
        if st["numrecs"] != int(r["numrecs"]) or st["scans"] != int(r["scans"]):
            raise SystemExit(f"FATAL: {run}: numrecs/scans {st['numrecs']}/{st['scans']} != pinned")
        payload = inten.tobytes()  # host little-endian int32
        rel = os.path.join("samples", ID, SERIES, run + ".bin")
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(payload)
        cnt = collections.Counter(inten)
        top_val, top_n = cnt.most_common(1)[0]
        st.update({"run": run, "batch": r["batch"], "top_value": top_val,
                   "top_value_share": top_n / len(inten),
                   "frac_above_65535": st["n_above_65535"] / len(inten),
                   "frac_above_255": st["n_above_255"] / len(inten)})
        stats_all.append(st)
        tot_vals += len(inten)
        tot_gt16 += st["n_above_65535"]
        tot_gt8 += st["n_above_255"]
        gmax = max(gmax, st["intensity_max"])
        rows.append({
            "dataset_id": ID, "series_id": SERIES, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(inten),
            "role": "primary", "run": run, "batch": r["batch"],
            "source_resource": f"FILES/DERIVED_FILES/{run}.cdf", "source_sha256": r["sha256"],
            "scans": st["scans"], "min": st["intensity_min"], "max": st["intensity_max"],
            "n_above_65535": st["n_above_65535"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        print(f"{run}: points={len(inten)} scans={st['scans']} min={st['intensity_min']} "
              f"max={st['intensity_max']} >65535={st['n_above_65535']} "
              f"({100 * st['n_above_65535'] / len(inten):.4f}%) distinct={st['intensity_distinct']} "
              f"top={top_val}@{100 * top_n / len(inten):.2f}% flags={st['flag_count_total']} "
              f"empty_scans={st['empty_scans']}", flush=True)

    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "runs": len(rows), "values": tot_vals, "bytes": 4 * tot_vals,
        "n_above_65535": tot_gt16, "frac_above_65535": tot_gt16 / tot_vals,
        "n_above_255": tot_gt8, "frac_above_255": tot_gt8 / tot_vals,
        "max": gmax,
        "runs_with_max_above_65535": sum(1 for s in stats_all if s["intensity_max"] > 65535),
        "runs_with_max_above_2p24": sum(1 for s in stats_all if s["intensity_max"] >= 1 << 24),
        "per_run": stats_all,
    }
    with open(os.path.join(flt_dir, "run_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print(f"total: runs={len(rows)} values={tot_vals} bytes={4 * tot_vals} "
          f">65535={tot_gt16} ({100 * tot_gt16 / tot_vals:.4f}%) >255={100 * tot_gt8 / tot_vals:.2f}% "
          f"max={gmax} runs_with_max>65535={summary['runs_with_max_above_65535']}/{len(rows)}")


if __name__ == "__main__":
    main()
