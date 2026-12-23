"""Build samples for aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16 from local files only.

For every sources.tsv row (time order): re-check meta.bin with
cfradial_pin.check_prefix against the pinned layout, read RHOHV.be/CCORH.be,
convert big-endian int16 to little-endian int16 (values unchanged, stored
[time, range] order, -32768 fill kept in place), apply the sweep exclusion
rules (shared with verify via EXCLUSION below; both series are kept or dropped
together) and write
  samples/<id>/santa_elena_ppi2deg_rhohv_i16/<stem>.bin
  samples/<id>/santa_elena_ppi2deg_ccorh_i16/<stem>.bin
plus index/<id>/samples.jsonl and filtered/<id>/build_stats.json.

usage: build_samples.py <recipe_dir> <data_root>
"""
import array
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfradial_pin as pin  # noqa: E402
from sweep_tool import COLS  # noqa: E402

DATASET_ID = "aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16"
# Exclusion thresholds (verify_samples.py restates them independently).
CCORH_FILL_MAX = 0.80          # drop when CCORH fill share >= 0.80
RHOHV_FILL_MAX = 0.01          # drop when RHOHV fill share > 0.01
RHOHV_MIN_DISTINCT = 32        # drop when RHOHV has < 32 distinct codes
CCORH_CLUTTER_CODE = 1000      # 10.00 dB clutter power removed
CCORH_CLUTTER_MIN_SHARE = 0.002  # drop when < 0.2% of gates have CCORH >= 10 dB (no echo / transmitter off)


def be_to_le(data):
    a = array.array("h")
    a.frombytes(data)
    if sys.byteorder == "little":
        a.byteswap()  # source is big-endian
    return a


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "sweeps")
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (samples_root, index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(index_dir)
    os.makedirs(filt_dir, exist_ok=True)
    sids = {name: pin.SERIES[name][0] for name in ("RHOHV", "CCORH")}
    for sid in sids.values():
        os.makedirs(os.path.join(samples_root, sid))
    rows = [dict(zip(COLS, line.rstrip("\n").split("\t")))
            for line in open(os.path.join(recipe_dir, "sources.tsv")).readlines()[1:] if line.strip()]
    n = pin.N_TIME * pin.N_RANGE
    index, kept, excluded = [], [], []
    seen = set()
    for r in rows:
        stem = os.path.basename(r["key"])[:-3]
        d = os.path.join(dl, stem)
        info = pin.check_prefix(open(os.path.join(d, "meta.bin"), "rb").read(), int(r["size_bytes"]), r["key"])
        if info["meta_len"] != int(r["meta_len"]):
            raise SystemExit(f"{stem}: meta_len mismatch")
        arrs, st = {}, {}
        for name, col in (("RHOHV", "rhohv"), ("CCORH", "ccorh")):
            if info["layout"][name] != (int(r[col + "_begin"]), int(r[col + "_vsize"])):
                raise SystemExit(f"{stem}: {name} layout differs from sources.tsv")
            raw = open(os.path.join(d, name + ".be"), "rb").read()
            pin.check_block(name, raw)  # fatal on wrong length / out-of-range codes
            a = be_to_le(raw)
            vals = [x for x in a if x != pin.FILL]
            st[name] = {"fill": n - len(vals), "distinct": len(set(vals)),
                        "min": min(vals) if vals else None, "max": max(vals) if vals else None}
            if name == "CCORH":
                st[name]["clutter_ge_10db"] = sum(1 for x in vals if x >= CCORH_CLUTTER_CODE)
            arrs[name] = a
        reasons = []
        if st["CCORH"]["fill"] / n >= CCORH_FILL_MAX:
            reasons.append("ccorh_fill_ge_80pct")
        if st["RHOHV"]["fill"] / n > RHOHV_FILL_MAX:
            reasons.append("rhohv_fill_gt_1pct")
        if st["RHOHV"]["distinct"] < RHOHV_MIN_DISTINCT:
            reasons.append("rhohv_lt_32_distinct")
        if st["CCORH"]["clutter_ge_10db"] / n < CCORH_CLUTTER_MIN_SHARE:
            reasons.append("no_echo_ccorh_clutter_lt_0.2pct")
        digests = {name: hashlib.sha256(arrs[name].tobytes()).hexdigest() for name in arrs}
        if any(dg in seen for dg in digests.values()):
            reasons.append("duplicate")
        rec = {"stem": stem, "key": r["key"], "sweep_start_utc": info["time_coverage_start"], "stats": st}
        if reasons:
            rec["reasons"] = reasons
            excluded.append(rec)
            print(f"exclude {stem} {reasons}", flush=True)
            continue
        seen.update(digests.values())
        kept.append(rec)
        for name, a in arrs.items():
            sid = sids[name]
            rel = os.path.join("samples", DATASET_ID, sid, stem + ".bin")
            b = a.tobytes()
            with open(os.path.join(data_root, rel), "wb") as f:
                f.write(b)
            index.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(b), "value_count": n,
                "shape": [pin.N_TIME, pin.N_RANGE], "axes": ["ray", "range_gate"],
                "source_key": r["key"], "source_version_id": r["version_id"],
                "source_variable": name, "sweep_start_utc": info["time_coverage_start"],
                "fill_value": pin.FILL, "fill_count": st[name]["fill"],
                "min": st[name]["min"], "max": st[name]["max"], "distinct_codes": st[name]["distinct"],
                "sha256": digests[name],
            })
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(x["sample_size_bytes"] for x in index)
    fills = [k["stats"]["CCORH"]["fill"] / n for k in kept]
    stats = {"dataset_id": DATASET_ID, "pinned_sweeps": len(rows), "kept_sweeps": len(kept),
             "excluded_sweeps": len(excluded), "samples": len(index), "total_size_bytes": total,
             "ccorh_fill_share_min": min(fills) if fills else None,
             "ccorh_fill_share_max": max(fills) if fills else None,
             "ccorh_fill_share_mean": sum(fills) / len(fills) if fills else None,
             "excluded": excluded, "kept": kept}
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    if len(kept) < 20:
        raise SystemExit(f"only {len(kept)} sweeps kept; expected >= 20")
    print(f"kept={len(kept)} excluded={len(excluded)} samples={len(index)} total_bytes={total} "
          f"ccorh_fill_mean={stats['ccorh_fill_share_mean']:.4f}")


if __name__ == "__main__":
    main()
