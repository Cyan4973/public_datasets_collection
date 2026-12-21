#!/usr/bin/env python3
"""Independent verifier for the USGS ENHD drainage-area / path-length recipe.

Re-derives every sample from the downloaded CSV with its own parse path
(csv.DictReader keyed by column name, Decimal-checked text parsing, struct
packing) and compares byte for byte. Same missing-value policy as
scripts/enhd_build.py (documented there and in manifest.toml):
empty / "NA" / non-finite / negative cells dropped, exact 0 kept, rows with
empty vpuid dropped, undocumented vpuid or unparsable cell fatal.

Additional checks:
  * index rows: required fields, sizes, sha256, min/max from stored doubles
  * manifest sample_count / total_size_bytes per primary series
  * degeneracy: >= 1000 values, >= 100 distinct, top value share < 0.80,
    not constant
  * network semantics (whole CSV, before the missing-value filter):
      - pathlength(comid) == pathlength(tocomid) + lengthkm(tocomid)
        within 0.002 km for rows whose tocomid is a listed comid
      - totdasqkm(comid) >= areasqkm(comid) - 0.001
      - totdasqkm(tocomid) >= totdasqkm(comid) - 0.001 (downstream growth)
    each reported, with a floor on the passing share
  * the two primary series are not byte-identical in any VPU
"""
import argparse
import collections
import csv
import decimal
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64"
VPUS = ("01", "02", "03N", "03S", "03W", "04", "05", "06", "07", "08", "09",
        "10L", "10U", "11", "12", "13", "14", "15", "16", "17", "18")
COLUMNS = {"enhd_totdasqkm_f64": "totdasqkm", "enhd_pathlength_f64": "pathlength"}
MAX_DROP_FRACTION = 0.25
MIN_PATH_CHAIN_SHARE = 0.999
MIN_TOTDA_GE_AREA_SHARE = 0.999
MIN_DOWNSTREAM_GROWTH_SHARE = 0.999
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count",
                  "float_format")

csv.field_size_limit(1 << 20)


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    raise SystemExit(1)


def cell_value(text):
    """Policy: returns double or None (dropped); fatal on garbage."""
    t = text.strip()
    if t == "" or t == "NA":
        return None, "empty"
    try:
        d = decimal.Decimal(t)
    except decimal.InvalidOperation:
        fail(f"unparsable cell {text!r}")
    if not d.is_finite():
        return None, "nonfinite"
    v = float(t)
    if not math.isfinite(v):
        return None, "nonfinite"
    if d < 0:
        return None, "negative"
    return v, "kept"


def opt_float(text):
    t = text.strip()
    if t in ("", "NA"):
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def id_value(text):
    """Integer ID; R writes round IDs in scientific notation (e.g. 1.7e+07)."""
    t = text.strip()
    if t in ("", "NA"):
        return 0
    try:
        d = decimal.Decimal(t)
    except decimal.InvalidOperation:
        fail(f"unparsable id {text!r}")
    if not d.is_finite() or d != d.to_integral_value():
        fail(f"non-integral id {text!r}")
    return int(d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root
    csv_path = os.path.join(root, "downloads", DATASET_ID, "enhd_nhdplusatts.csv")
    if not os.path.isfile(csv_path):
        fail(f"missing {csv_path}")

    packed = {s: {v: bytearray() for v in VPUS} for s in COLUMNS}
    drops = {s: {v: collections.Counter() for v in VPUS} for s in COLUMNS}
    rows_vpu = collections.Counter()
    no_vpu = 0
    net = {}  # int comid -> (int tocomid or 0, lengthkm, pathlength, totdasqkm)
    n_rows = 0
    ge_area_ok = ge_area_n = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            n_rows += 1
            if None in rec or any(v is None for v in rec.values()):
                fail(f"ragged row {n_rows}")
            comid = id_value(rec["comid"])
            to_id = id_value(rec["tocomid"])
            net[comid] = (to_id, opt_float(rec["lengthkm"]),
                          opt_float(rec["pathlength"]), opt_float(rec["totdasqkm"]))
            ta, ar = opt_float(rec["totdasqkm"]), opt_float(rec["areasqkm"])
            if ta is not None and ar is not None and ta >= 0 and ar >= 0:
                ge_area_n += 1
                ge_area_ok += ta >= ar - 0.001
            vpu = rec["vpuid"].strip()
            if vpu in ("", "NA"):
                no_vpu += 1
                continue
            if vpu not in packed["enhd_totdasqkm_f64"]:
                fail(f"undocumented vpuid {vpu!r} at row {n_rows}")
            rows_vpu[vpu] += 1
            for s, c in COLUMNS.items():
                v, why = cell_value(rec[c])
                if v is None:
                    drops[s][vpu][why] += 1
                else:
                    packed[s][vpu] += struct.pack("<d", v)
    print(f"csv_rows={n_rows} rows_without_vpuid={no_vpu} distinct_comids={len(net)}")
    if len(net) != n_rows:
        fail(f"duplicate comids: {n_rows - len(net)}")

    # network semantics
    chain_n = chain_ok = grow_n = grow_ok = 0
    for comid, (to, lk, pl, ta) in net.items():
        if to == 0 or to not in net:
            continue
        _, lk2, pl2, ta2 = net[to]
        if pl is not None and pl2 is not None and lk2 is not None:
            chain_n += 1
            chain_ok += abs(pl - (pl2 + lk2)) <= 0.002
        if ta is not None and ta2 is not None and ta >= 0 and ta2 >= 0:
            grow_n += 1
            grow_ok += ta2 >= ta - 0.001
    del net
    shares = {
        "pathlength_chain": (chain_ok, chain_n, MIN_PATH_CHAIN_SHARE),
        "totdasqkm_ge_areasqkm": (ge_area_ok, ge_area_n, MIN_TOTDA_GE_AREA_SHARE),
        "totdasqkm_downstream_growth": (grow_ok, grow_n, MIN_DOWNSTREAM_GROWTH_SHARE),
    }
    for name, (ok, n, floor) in shares.items():
        share = ok / n if n else 0.0
        print(f"network_check {name}: {ok}/{n} = {share:.6f} (floor {floor})")
        if n < 100000 or share < floor:
            fail(f"network check {name} below floor")

    # index
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    by_key = {}
    for r in rows:
        for k in REQUIRED_INDEX:
            if k not in r:
                fail(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (DATASET_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"bad index typing {r['sample_path']}")
        key = (r["series_id"], r["vpuid"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    expect_keys = {(s, v) for s in COLUMNS for v in VPUS}
    if set(by_key) != expect_keys:
        fail(f"index keys mismatch: missing {sorted(expect_keys - set(by_key))} extra {sorted(set(by_key) - expect_keys)}")

    totals = collections.defaultdict(lambda: [0, 0])
    for (s, vpu), r in sorted(by_key.items()):
        want = bytes(packed[s][vpu])
        path = os.path.join(root, r["sample_path"])
        if r["sample_path"] != os.path.join("samples", DATASET_ID, s, f"vpu_{vpu}.bin"):
            fail(f"unexpected sample path {r['sample_path']}")
        got = open(path, "rb").read()
        if got != want:
            fail(f"{s} vpu {vpu}: sample bytes differ from re-derivation ({len(got)} vs {len(want)})")
        n = len(got) // 8
        if r["value_count"] != n or r["sample_size_bytes"] != len(got) or os.path.getsize(path) != len(got):
            fail(f"{s} vpu {vpu}: size fields mismatch")
        if r["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{s} vpu {vpu}: sha256 mismatch")
        d = drops[s][vpu]
        if (r["dropped_empty"], r["dropped_nonfinite"], r["dropped_negative"], r["source_rows"]) != (
                d["empty"], d["nonfinite"], d["negative"], rows_vpu[vpu]):
            fail(f"{s} vpu {vpu}: drop counters mismatch")
        if sum(d.values()) / rows_vpu[vpu] > MAX_DROP_FRACTION:
            fail(f"{s} vpu {vpu}: too many dropped cells")
        vals = struct.unpack(f"<{n}d", got)
        if n < 1000:
            fail(f"{s} vpu {vpu}: {n} values < 1000")
        cnt = collections.Counter(vals)
        top_v, top_n = cnt.most_common(1)[0]
        if len(cnt) < 100:
            fail(f"{s} vpu {vpu}: only {len(cnt)} distinct values")
        if top_n / n >= 0.80:
            fail(f"{s} vpu {vpu}: fill value {top_v} share {top_n / n:.3f}")
        if min(vals) < 0 or any(not math.isfinite(v) for v in vals):
            fail(f"{s} vpu {vpu}: negative or non-finite value stored")
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"{s} vpu {vpu}: index min/max mismatch")
        if r["distinct_values"] != len(cnt):
            fail(f"{s} vpu {vpu}: distinct count mismatch")
        totals[s][0] += 1
        totals[s][1] += len(got)
        print(f"ok {s} vpu={vpu} values={n} distinct={len(cnt)} top_share={top_n / n:.4f} "
              f"zero={cnt.get(0.0, 0)} dropped={dict(d)}")

    for vpu in VPUS:
        if packed["enhd_totdasqkm_f64"][vpu] == packed["enhd_pathlength_f64"][vpu]:
            fail(f"vpu {vpu}: the two series are identical")

    # stray files
    for s in COLUMNS:
        d = os.path.join(root, "samples", DATASET_ID, s)
        extra = sorted(set(os.listdir(d)) - {f"vpu_{v}.bin" for v in VPUS})
        if extra:
            fail(f"stray files in {d}: {extra}")

    m = tomllib.load(open(args.manifest, "rb"))
    prim = {x["id"]: x for x in m["series"] if x.get("role") == "primary"}
    if set(prim) != set(COLUMNS):
        fail(f"manifest primary series {sorted(prim)} != {sorted(COLUMNS)}")
    for s, (cnt_s, size_s) in totals.items():
        if prim[s]["sample_count"] != cnt_s or prim[s]["total_size_bytes"] != size_s:
            fail(f"manifest totals for {s}: manifest {prim[s]['sample_count']}/{prim[s]['total_size_bytes']}"
                 f" realized {cnt_s}/{size_s}")
        print(f"series_total {s} samples={cnt_s} bytes={size_s}")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
