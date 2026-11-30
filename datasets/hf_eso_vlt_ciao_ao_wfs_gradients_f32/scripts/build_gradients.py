#!/usr/bin/env python3
"""Build: decode the GRADIENTS HDU of each pinned CIAO AOT record to raw LE float32.

Local files only. For every row of members.tsv: inflate the .fits.gz with stdlib
zlib (CRC32/ISIZE checked), walk all HDUs in 2880-byte blocks, apply the record
policy below, and write the GRADIENTS data unit (big-endian IEEE float32,
NAXIS1=68 subapertures fastest, NAXIS2=2 slope axes, NAXIS3=15000 frames) as
little-endian float32 with an unchanged bit pattern.

Record policy (verify.py re-derives it independently):
  keep only if HO and TT loop STATUS == 'Closed' in AOT_LOOPS,
  |HO FRAMERATE - 500 Hz| <= 1 Hz, GRADIENTS BITPIX=-32 with axes
  [68, 2, 15000], no non-identity BSCALE/BZERO, every value finite,
  the record is not constant, and at most 50% of values are exactly zero.
Excluded records are listed with reasons in ingest_stats.json; nothing is imputed.
Usage: build_gradients.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import sys
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ciao_fits import inflate_gzip_member, loops_rows, walk_hdus  # noqa: E402

DATASET_ID = "hf_eso_vlt_ciao_ao_wfs_gradients_f32"
SERIES_ID = "ciao_wfs_gradients_f32"
AXES = [68, 2, 15000]
NVAL = 68 * 2 * 15000
NOMINAL_HZ = 500.0
MAX_ZERO_FRACTION = 0.5


def sample_name(member: str, ut: str) -> str:
    stem = os.path.basename(member)[: -len(".fits.gz")].replace(":", "")
    return f"{ut}_{stem}.bin"


def decode_record(path: str) -> tuple[dict, array | None, str | None]:
    buf = inflate_gzip_member(open(path, "rb").read())
    hdus = walk_hdus(buf)
    prim = hdus[0]["cards"]
    meta = {"arcfile": prim.get("ARCFILE"), "telescop": prim.get("TELESCOP"),
            "date_beg": prim.get("DATE-BEG"), "exptime_s": prim.get("EXPTIME")}
    loops = [h for h in hdus if h["extname"] == "AOT_LOOPS"]
    grads = [h for h in hdus if h["extname"] == "GRADIENTS"]
    if len(loops) != 1 or len(grads) != 1:
        return meta, None, f"expected one AOT_LOOPS and one GRADIENTS HDU, got {len(loops)}/{len(grads)}"
    rows = {r["UID"]: r for r in loops_rows(buf, loops[0])}
    ho, tt = rows.get("HO Loop"), rows.get("TT Loop")
    if not ho or not tt:
        return meta, None, "AOT_LOOPS lacks HO Loop or TT Loop row"
    meta.update(ho_status=ho["STATUS"], tt_status=tt["STATUS"], framerate_hz=ho["FRAMERATE"])
    if ho["STATUS"] != "Closed" or tt["STATUS"] != "Closed":
        return meta, None, f"loop not closed (HO={ho['STATUS']}, TT={tt['STATUS']})"
    if not (isinstance(ho["FRAMERATE"], float) and abs(ho["FRAMERATE"] - NOMINAL_HZ) <= 1.0):
        return meta, None, f"frame rate {ho['FRAMERATE']!r} not within 1 Hz of 500 Hz"
    g = grads[0]
    c = g["cards"]
    if g["xtension"] != "IMAGE" or g["bitpix"] != -32 or g["axes"] != AXES:
        return meta, None, f"GRADIENTS shape/type {g['xtension']} {g['bitpix']} {g['axes']}"
    if c.get("BSCALE", 1) != 1 or c.get("BZERO", 0) != 0:
        return meta, None, "GRADIENTS has non-identity BSCALE/BZERO"
    if g["data_size"] != NVAL * 4:
        return meta, None, f"GRADIENTS data size {g['data_size']}"
    vals = array("f")
    vals.frombytes(buf[g["data_offset"] : g["data_offset"] + NVAL * 4])
    if sys.byteorder == "little":
        vals.byteswap()  # big-endian FITS -> native little-endian, bit pattern unchanged
    if not all(map(math.isfinite, vals)):
        return meta, None, "non-finite GRADIENTS value"
    lo, hi = min(vals), max(vals)
    if lo == hi:
        return meta, None, "constant GRADIENTS record"
    zeros = vals.count(0.0)
    if zeros / NVAL > MAX_ZERO_FRACTION:
        return meta, None, f"zero fraction {zeros / NVAL:.4f} > {MAX_ZERO_FRACTION}"
    return meta, vals, None


def main() -> None:
    recipe, root = sys.argv[1], sys.argv[2]
    if sys.byteorder != "little":
        raise SystemExit("build expects a little-endian host")
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(out_dir, f))
    labels = {r["file"]: r for r in csv.DictReader(open(os.path.join(dl, "labels.csv")))}
    members = list(csv.DictReader(open(os.path.join(recipe, "members.tsv")), delimiter="\t"))
    rows, excluded, per = [], [], []
    global_distinct: set[float] = set()
    global_zero = 0
    for m in members:
        base = os.path.basename(m["name"])
        lab = labels.get(base)
        if not lab or lab["night"] != m["night"] or lab["telescope"] != m["telescope"]:
            raise SystemExit(f"labels.csv disagrees with members.tsv for {base}")
        path = os.path.join(dl, "records", base)
        meta, vals, reason = decode_record(path)
        if meta.get("telescop") != f"ESO-VLTI-A{m['telescope'][-1]}":
            raise SystemExit(f"{base}: TELESCOP {meta.get('telescop')!r} vs {m['telescope']}")
        if reason:
            excluded.append({"member": m["name"], "reason": reason, **meta})
            print(f"exclude {base}: {reason}")
            continue
        raw = vals.tobytes()
        name = sample_name(m["name"], m["telescope"])
        dest = os.path.join(out_dir, name)
        with open(dest + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(dest + ".tmp", dest)
        zeros = vals.count(0.0)
        distinct = set(vals)
        global_distinct |= distinct
        global_zero += zeros
        mean = math.fsum(vals) / NVAL
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "sample_path": os.path.relpath(dest, root),
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(raw), "value_count": NVAL,
            "shape": [15000, 2, 68], "axes": ["loop_frame", "slope_axis_xy", "subaperture"],
            "natural_record_kind": "ciao_aot_30s_closed_loop_telemetry_record",
            "source_shard": m["shard"] + ".tar", "source_member": m["name"],
            "source_data_offset": int(m["data_offset"]), "source_member_bytes": int(m["size"]),
            "night": m["night"], "telescope": m["telescope"], "date_beg": meta["date_beg"],
            "framerate_hz": meta["framerate_hz"],
            "seeing_arcsec": float(lab["seeing_arcsec"]), "tau0_ms": float(lab["tau0_ms"]),
            "min": float(min(vals)), "max": float(max(vals)), "mean": mean,
            "zero_fraction": zeros / NVAL, "distinct_values": len(distinct),
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
        }
        rows.append(row)
        per.append({k: row[k] for k in ("sample_path", "night", "telescope", "min", "max",
                                         "zero_fraction", "distinct_values")})
        print(f"wrote {name} min={row['min']:.4f} max={row['max']:.4f} "
              f"zero={row['zero_fraction']:.4%} distinct={len(distinct)}")
    if not rows:
        raise SystemExit("no records kept")
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    total_vals = NVAL * len(rows)
    sorted_d = sorted(global_distinct)
    nonzero_abs = min(abs(v) for v in sorted_d if v != 0.0)
    stats = {
        "dataset_id": DATASET_ID, "members_pinned": len(members), "records_kept": len(rows),
        "records_excluded": excluded, "total_values": total_vals,
        "total_bytes": total_vals * 4,
        "nights": len({r["night"] for r in rows}),
        "telescopes": dict(Counter(r["telescope"] for r in rows)),
        "global_min": sorted_d[0], "global_max": sorted_d[-1],
        "global_zero_fraction": global_zero / total_vals,
        "global_distinct_values": len(sorted_d),
        "smallest_nonzero_abs_value": nonzero_abs,
        "per_record": per,
    }
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "per_record"}, indent=1))


if __name__ == "__main__":
    main()
