#!/usr/bin/env python3
"""Build: decode the 90 local ELS products into [rows x 8] little-endian uint16.

Per product (products.tsv order): every 40-byte record is decoded; a row is
kept iff COLLAPSE_FLAG == 3 and none of its 8 DATA items equals the fill
65535; the 8 anode counts of kept rows are appended in file order. One
sample per product. Uses only local files.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import els_common as ec  # noqa: E402


def decode(buf: bytes, rows: int) -> tuple[array, dict]:
    out = array("H")
    unpack = struct.Struct(">BBHHHHH8H").unpack_from
    stats = {"rows_total": rows, "rows_dropped_collapse_flag": 0, "rows_dropped_fill": 0}
    tmode = collections.Counter()
    ewidth = collections.Counter()
    awidth = collections.Counter()
    flags = collections.Counter()
    for i in range(rows):
        tm, cf, off, fe, le, fa, la, *d = unpack(buf, i * 40 + 12)
        if cf != ec.KEEP_COLLAPSE_FLAG:
            stats["rows_dropped_collapse_flag"] += 1
            flags[cf] += 1
            continue
        if ec.FILL in d:
            stats["rows_dropped_fill"] += 1
            continue
        out.extend(d)
        tmode[tm] += 1
        ewidth[le - fe + 1] += 1
        awidth[la - fa + 1] += 1
    stats["rows_kept"] = len(out) // 8
    stats["dropped_collapse_flags"] = {str(k): v for k, v in sorted(flags.items())}
    stats["kept_rows_by_telemetry_mode"] = {str(k): v for k, v in sorted(tmode.items())}
    stats["kept_rows_by_energy_steps_summed"] = {str(k): v for k, v in sorted(ewidth.items())}
    stats["kept_rows_by_azimuth_sectors_summed"] = {str(k): v for k, v in sorted(awidth.items())}
    return out, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--products", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", ec.DATASET_ID)
    sdir = os.path.join(root, "samples", ec.DATASET_ID, ec.SERIES_ID)
    idir = os.path.join(root, "index", ec.DATASET_ID)
    fdir = os.path.join(root, "filtered", ec.DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(sdir, f))
    with open(a.products, encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        prods = [dict(zip(hdr, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    index_rows = []
    agg = collections.Counter()
    total_bytes = total_vals = 0
    for p in prods:
        pid, rows, size = p["product_id"], int(p["rows"]), int(p["size_bytes"])
        dat = os.path.join(dl, pid, pid + ".DAT")
        buf = open(dat, "rb").read()
        if len(buf) != size or size != rows * 40:
            raise SystemExit(f"FATAL {pid}: size {len(buf)} != {size}")
        if hashlib.md5(buf).hexdigest() != p["md5"]:
            raise SystemExit(f"FATAL {pid}: md5 mismatch")
        vals, st = decode(buf, rows)
        if st["rows_total"] and (st["rows_total"] - st["rows_dropped_collapse_flag"]) / st["rows_total"] < ec.MIN_FLAG3_SHARE:
            raise SystemExit(f"FATAL {pid}: COLLAPSE_FLAG==3 share below {ec.MIN_FLAG3_SHARE}")
        if st["rows_kept"] < ec.MIN_ROWS:
            raise SystemExit(f"FATAL {pid}: only {st['rows_kept']} kept rows")
        mn, mx = min(vals), max(vals)
        le = array("H", vals)
        if sys.byteorder != "little":
            le.byteswap()
        data = le.tobytes()
        rel = os.path.join("samples", ec.DATASET_ID, ec.SERIES_ID, pid + ".bin")
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(data)
        row = {
            "dataset_id": ec.DATASET_ID,
            "series_id": ec.SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "sample_shape": [st["rows_kept"], 8],
            "source_product_id": pid,
            "month": p["month"],
            "source_start_time": p["start_time"],
            "source_target_name": p["target"],
            "source_md5": p["md5"],
            "min": mn,
            "max": mx,
            "zero_fraction": round(vals.count(0) / len(vals), 6),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        row.update(st)
        index_rows.append(row)
        for k, v in st["kept_rows_by_telemetry_mode"].items():
            agg["tm" + k] += v
        for k, v in st["kept_rows_by_energy_steps_summed"].items():
            agg["e" + k] += v
        agg["fill"] += st["rows_dropped_fill"]
        agg["flag"] += st["rows_dropped_collapse_flag"]
        total_bytes += len(data)
        total_vals += len(vals)
        print(f"sample {pid} rows={rows} kept={st['rows_kept']} dropped_flag={st['rows_dropped_collapse_flag']} "
              f"dropped_fill={st['rows_dropped_fill']} min={mn} max={mx} tm={st['kept_rows_by_telemetry_mode']}", flush=True)
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"samples": len(index_rows), "total_size_bytes": total_bytes, "value_count": total_vals,
               "aggregate": dict(sorted(agg.items()))}
    with open(os.path.join(fdir, "build_summary.json"), "w", encoding="ascii") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
