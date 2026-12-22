#!/usr/bin/env python3
"""Build one uint32 freight-revenue sample per PUWS data year from local zips.

For each year in resources.tsv: open the pinned record member (name/size/CRC
checked), parse every 247-byte record line in published order, keep field 16
(Freight Revenue, whole USD, cols 55-63) as uint32 little-endian, and write
samples/<id>/freight_revenue_usd_u32/<year>.bin plus one index row.
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import puws  # noqa: E402

RECIPE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root
    did, sid = puws.DATASET_ID, puws.SERIES_ID
    dl = os.path.join(root, "downloads", did)
    sample_dir = os.path.join(root, "samples", did, sid)
    index_dir = os.path.join(root, "index", did)
    filt_dir = os.path.join(root, "filtered", did)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    resources = puws.read_resources(RECIPE_DIR)
    expected_files = {"%d.bin" % r["year"] for r in resources}
    for name in os.listdir(sample_dir):
        if name not in expected_files:
            os.remove(os.path.join(sample_dir, name))
    rows = []
    stats_all = {}
    total_bytes = 0
    total_vals = 0
    for res in resources:
        year = res["year"]
        zpath = os.path.join(dl, res["zip_name"])
        if not os.path.isfile(zpath) or os.path.getsize(zpath) != res["zip_bytes"]:
            raise SystemExit("missing or wrong-size local zip %s (run download.sh)" % zpath)
        zf, fh = puws.open_member(zpath, res)
        with zf, fh:
            vals, st = puws.parse_stream(fh)
        if st["records"] != res["expected_records"]:
            raise SystemExit("%d: %d records != pin %d" % (year, st["records"], res["expected_records"]))
        data = puws.to_le_bytes(vals)
        rel = "samples/%s/%s/%d.bin" % (did, sid, year)
        tmp = os.path.join(root, rel) + ".tmp"
        with open(tmp, "wb") as out:
            out.write(data)
        os.replace(tmp, os.path.join(root, rel))
        sv = sorted(vals)
        big = sum(1 for v in vals if v > 0xFFFF)
        row = {"dataset_id": did, "series_id": sid, "sample_path": rel,
               "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
               "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(vals),
               "data_year": year, "source_zip": res["zip_name"], "source_member": res["member"],
               "source_records": st["records"],
               "blank_revenue_dropped": st["blank_revenue_dropped"],
               "malformed_revenue_dropped": st["malformed_revenue_dropped"],
               "zero_revenue_kept": st["zero_revenue_kept"],
               "min": sv[0], "max": sv[-1],
               "sha256": hashlib.sha256(data).hexdigest()}
        rows.append(row)
        st.update({"median": pct(sv, 0.5), "p99": pct(sv, 0.99), "gt65535_frac": round(big / len(vals), 5),
                   "distinct": len(set(vals))})
        stats_all[str(year)] = st
        total_bytes += len(data)
        total_vals += len(vals)
        print("built %d records=%d values=%d blank=%d malformed=%d zero=%d min=%d median=%d p99=%d max=%d "
              "gt65535=%.4f distinct=%d"
              % (year, st["records"], len(vals), st["blank_revenue_dropped"], st["malformed_revenue_dropped"],
                 st["zero_revenue_kept"], sv[0], st["median"], st["p99"], sv[-1], big / len(vals),
                 st["distinct"]), flush=True)
    idx = os.path.join(index_dir, "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"per_year": stats_all, "sample_count": len(rows), "total_size_bytes": total_bytes,
                   "total_values": total_vals}, fh, indent=1, sort_keys=True)
    print("samples=%d total_values=%d total_size_bytes=%d" % (len(rows), total_vals, total_bytes))


if __name__ == "__main__":
    main()
